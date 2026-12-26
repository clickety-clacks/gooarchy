#!/usr/bin/env python3
"""Headless Flavorings -> lock palette contract; no compositor or lock acquired.

Usage: python3 tests/e2e/lock-palette.py /path/to/pinned-flavorings-checkout
Requires Linux, bubblewrap, Rust, and PAM development/link libraries.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

root = Path(__file__).resolve().parents[2]
flavorings = Path(sys.argv[1]).resolve()
recipe = (root / 'packaging/gooarchy-flavorings/PKGBUILD').read_text()
pinned = re.search(r'^_upstream_commit=(\w+)$', recipe, re.M)[1]
assert subprocess.check_output(['git', '-C', str(flavorings), 'rev-parse', 'HEAD'], text=True).strip() == pinned

with tempfile.TemporaryDirectory(prefix='lock-palette-') as temporary:
    scratch = Path(temporary)
    workspace = scratch / 'system-tools'
    shutil.copytree(root / 'system-tools', workspace, ignore=lambda directory, names: {'target', 'vendor'} if Path(directory) == root / 'system-tools' else set())
    (workspace / 'vendor').symlink_to(root / 'system-tools/vendor', target_is_directory=True)
    # The source-version build script reads Git from the workspace parent.
    git_dir = subprocess.check_output(
        ['git', '-C', str(root), 'rev-parse', '--absolute-git-dir'], text=True).strip()
    (scratch / '.git').write_text(f'gitdir: {git_dir}\n')
    main = workspace / 'lock/src/main.rs'
    source = main.read_text().replace('fn main() {', 'fn lock_main() {', 1)
    # Build the production module and lookup unchanged, replacing only the entry
    # point in this disposable copy so the test cannot acquire a session lock.
    main.write_text(source + '''
fn main() {
    let p = if std::env::args().any(|arg| arg == "--parse") {
        let mut text = String::new();
        std::io::Read::read_to_string(&mut std::io::stdin(), &mut text).unwrap();
        render::parse_palette(&text)
    } else {
        render::lookup_theme()
    }.unwrap_or_default();
    println!("{:02x}{:02x}{:02x} {:02x}{:02x}{:02x} {:02x}{:02x}{:02x}",
        p.background[0], p.background[1], p.background[2],
        p.foreground[0], p.foreground[1], p.foreground[2],
        p.accent[0], p.accent[1], p.accent[2]);
}
''')
    native = scratch / 'native'
    native.mkdir()
    pam = next(Path(line.split('=>', 1)[1].strip()) for line in
               subprocess.check_output(['ldconfig', '-p'], text=True).splitlines()
               if 'libpam.so.0 ' in line and '=>' in line)
    (native / 'libpam.so').symlink_to(pam)
    build_env = os.environ.copy()
    build_env['PRODUCT_SOURCE_BUILD_COMMIT'] = subprocess.check_output(
        ['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    build_env['RUSTFLAGS'] = build_env.get('RUSTFLAGS', '') + f' -L native={native}'
    subprocess.run(['cargo', 'build', '--offline', '--target-dir', str(workspace / 'target'), '-q', '-p', 'gooarchy-lock'],
                   cwd=workspace, env=build_env, check=True)
    installed = scratch / 'installed'
    helper = installed / 'lib/gooarchy-flavorings'
    helper.mkdir(parents=True)
    shutil.copy2(flavorings / 'libexec/gooarchy-theme-lookup', helper)
    share = installed / 'share/gooarchy-flavorings'
    shutil.copytree(flavorings / 'themes', share / 'themes')
    config = scratch / 'config/gooarchy'
    config.mkdir(parents=True)
    (config / 'theme').write_text('watercolor-dream\n')
    commands = scratch / 'bin'
    commands.mkdir()
    # Controlled portal mode, without contacting the user's desktop session.
    portal = commands / 'gdbus'
    portal.write_text('#!/bin/sh\nprintf "(<uint32 %s>,)\\n" "$TEST_MODE"\n')
    portal.chmod(0o755)
    env = os.environ.copy()
    env.update(XDG_CONFIG_HOME=str(config.parent), PATH=f'{commands}:/usr/bin:/bin',
               DBUS_SESSION_BUS_ADDRESS='unix:path=/nonexistent', HOME=str(scratch))

    # Writable namespace directories let us add package mountpoints even on a
    # host that has never installed Flavorings. Existing entries stay read-only.
    mounts = []
    for directory in ('/usr/lib', '/usr/share'):
        mounts += ['--tmpfs', directory]
        for entry in sorted(Path(directory).iterdir()):
            if entry.name != 'gooarchy-flavorings':
                mounts += ['--ro-bind', str(entry), str(entry)]

    def run_in_namespace(command):
        return subprocess.check_output([
            'bwrap', '--ro-bind', '/', '/', '--unshare-net', '--unshare-pid',
            '--die-with-parent', '--dev', '/dev', *mounts, '--ro-bind', str(helper), '/usr/lib/gooarchy-flavorings',
            '--ro-bind', str(share), '/usr/share/gooarchy-flavorings',
            *command], env=env, text=True).strip()

    def lookup():
        return run_in_namespace([str(workspace / 'target/debug/gooarchy-lock')])

    for mode, portal_value in [('light', '2'), ('dark', '1')]:
        env['TEST_MODE'] = portal_value
        colors = tomllib.loads((share / f'themes/watercolor-dream-{mode}/colors.toml').read_text())
        expected = ' '.join(colors[key][1:].lower() for key in ('background', 'foreground', 'accent'))
        selected = run_in_namespace(['/usr/lib/gooarchy-flavorings/gooarchy-theme-lookup'])
        assert selected == f'/usr/share/gooarchy-flavorings/themes/watercolor-dream-{mode}', selected
        actual = lookup()
        assert actual == expected, (mode, actual, expected)
        print(f'PASS selected {mode} palette via pinned installed helper')
    # An unavailable selected catalogue falls back to the renderer defaults.
    shutil.rmtree(share / 'themes')
    assert lookup() == '0c2631 efd1ae 4f80b6'
    print('PASS unavailable theme uses renderer defaults')

    # Parser-only checks: Flavorings validates colors before returning a path.
    valid = 'background = "#123aBC"\nforeground = "#aBcDEF"\naccent = "#456789"\n'
    binary = str(workspace / 'target/debug/gooarchy-lock')
    cases = [
        ('valid mixed case', valid, '123abc abcdef 456789'),
        ('skip unrelated and wrong-length lines',
         'unrelated = "#zzzzzz"\nbackground = "#123"\n' + valid,
         '123abc abcdef 456789'),
        ('incomplete palette', 'background = "#123abc"\n', '0c2631 efd1ae 4f80b6'),
        ('abandon invalid hex before valid values',
         'background = "#zzzzzz"\n' + valid, '0c2631 efd1ae 4f80b6'),
        ('UTF-8 component boundary fallback',
         'background = "#1é234"\n' + valid, '0c2631 efd1ae 4f80b6'),
    ]
    for name, text, expected in cases:
        actual = subprocess.check_output([binary, '--parse'], input=text, text=True).strip()
        assert actual == expected, (name, actual)
        print(f'PASS parser contract: {name}')
