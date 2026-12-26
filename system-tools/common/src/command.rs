//! Finding commands on PATH, as Omarchy's scripts do with omarchy-cmd-present and
//! omarchy-cmd-missing before they use an optional program.
//!
//! Derived from Omarchy's bin/omarchy-cmd-present and bin/omarchy-cmd-missing at commit
//! 81145eb1fd41532fcae4310b26f860608e2eaf82. Changed: library functions instead of commands, and
//! the lookup is done here rather than by the shell's `command -v`, so shell builtins, functions
//! and aliases do not count; only executable files on PATH (or at a path given with a slash) do.
//!
//! Omarchy's copyright and license notice:
//!
//!   Copyright (c) David Heinemeier Hansson
//!
//!   Permission is hereby granted, free of charge, to any person obtaining
//!   a copy of this software and associated documentation files (the
//!   "Software"), to deal in the Software without restriction, including
//!   without limitation the rights to use, copy, modify, merge, publish,
//!   distribute, sublicense, and/or sell copies of the Software, and to
//!   permit persons to whom the Software is furnished to do so, subject to
//!   the following conditions:
//!
//!   The above copyright notice and this permission notice shall be
//!   included in all copies or substantial portions of the Software.
//!
//!   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
//!   EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
//!   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
//!   NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
//!   LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
//!   OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
//!   WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

use std::env;
use std::ffi::OsStr;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

/// True when every one of `names` is a command that can be run (omarchy-cmd-present).
pub fn present(names: &[&str]) -> bool {
    let path = env::var_os("PATH").unwrap_or_default();
    names.iter().all(|name| find_in(&path, name).is_some())
}

/// True when any of `names` is not a command that can be run (omarchy-cmd-missing).
pub fn missing(names: &[&str]) -> bool {
    !present(names)
}

/// Where `name` would be run from: the first executable file called `name` in a PATH directory,
/// or `name` itself when it contains a slash.
pub fn find(name: &str) -> Option<PathBuf> {
    find_in(&env::var_os("PATH").unwrap_or_default(), name)
}

/// True for a file (or a symlink to one) with an execute bit set.
pub fn is_executable(path: &Path) -> bool {
    path.metadata()
        .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}

fn find_in(path: &OsStr, name: &str) -> Option<PathBuf> {
    if name.is_empty() {
        return None;
    }
    if name.contains('/') {
        let candidate = PathBuf::from(name);
        return is_executable(&candidate).then_some(candidate);
    }
    // An empty PATH entry means the current directory, as it does for the shell.
    env::split_paths(path)
        .map(|dir| {
            if dir.as_os_str().is_empty() {
                PathBuf::from(".")
            } else {
                dir
            }
        })
        .map(|dir| dir.join(name))
        .find(|candidate| is_executable(candidate))
}
