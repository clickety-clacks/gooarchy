use std::env;
use std::process::ExitCode;

fn main() -> ExitCode {
    scottland_source::run("gooarchy", common::BUILD_COMMIT, env::args_os().skip(1))
}
