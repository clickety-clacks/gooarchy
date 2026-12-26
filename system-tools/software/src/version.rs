use crate::commands::{Runner, args, output_text};
use common::Failure;
use std::io::Write;

const BUILD_COMMIT: &str = env!("GOOARCHY_SOFTWARE_BUILD_COMMIT");

pub fn report(runner: &Runner, output: &mut impl Write) -> Result<(), Failure> {
    let gooarchy = installed_package(runner, "gooarchy")?;
    let scottland = installed_package(runner, "scottland")?;
    writeln!(output, "Gooarchy: {gooarchy} (commit {BUILD_COMMIT})")?;
    writeln!(output, "Scottland: {scottland}")?;
    Ok(())
}

fn installed_package(runner: &Runner, name: &str) -> Result<String, Failure> {
    let result = runner.output("pacman", &args(&["-Q", "--", name]))?;
    if result.status.success() {
        Ok(output_text(&result).trim().to_owned())
    } else {
        Ok("not installed".to_owned())
    }
}
