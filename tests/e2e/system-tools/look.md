# Look argument dispatch journey

On an isolated Linux test installation with bubblewrap and Python 3, build and run:

```sh
cargo build --locked --manifest-path system-tools/Cargo.toml -p gooarchy -p gooarchy-look
python3 tests/e2e/system-tools/look.py system-tools/target/debug
```

The journey invokes `gooarchy look`, which executes the sibling look binary.
A private home, configuration, theme catalogue and executable helper fixtures
exercise dispatch without changing the installed desktop. It checks normal theme,
wallpaper and font commands, picker choices, help, malformed argument counts,
non-UTF-8 command/value handling, Unicode values, and helper output and failures.
The helpers record their actual argument vectors. Helper exit 7 is reported by
the CLI as exit 1, preserving the existing failure contract.

This is CLI integration coverage with fixture helpers. It does not assert real
Flavorings rendering or Omarchy Ask behavior. For installed desktop acceptance,
run the appearance and desktop integration runbooks in `docs/e2e/` separately.
