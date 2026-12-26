use std::path::Path;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-env-changed=PRODUCT_SOURCE_BUILD_COMMIT");
    let output = Command::new("git")
        .args([
            "rev-parse",
            "HEAD",
            "--path-format=absolute",
            "--git-path",
            "HEAD",
            "--git-common-dir",
            "--symbolic-full-name",
            "HEAD",
        ])
        .output()
        .expect("git is required to identify the Gooarchy source commit");
    assert!(
        output.status.success(),
        "could not read the Gooarchy source commit"
    );
    let stdout = String::from_utf8(output.stdout).expect("git output is UTF-8");
    let mut lines = stdout.lines();
    let commit = lines.next().expect("git returned no commit");
    assert!(
        commit.len() == 40 && commit.bytes().all(|byte| byte.is_ascii_hexdigit()),
        "git returned an invalid Gooarchy source commit"
    );
    let head = lines.next().expect("git returned no HEAD path");
    let common = Path::new(lines.next().expect("git returned no common directory"));
    println!("cargo:rerun-if-changed={head}");
    // A commit on a branch moves its ref without rewriting HEAD.
    if let Some(reference) = lines.next().filter(|name| name.starts_with("refs/")) {
        let loose = common.join(reference);
        if loose.is_file() {
            println!("cargo:rerun-if-changed={}", loose.display());
        } else {
            println!(
                "cargo:rerun-if-changed={}",
                common.join("packed-refs").display()
            );
            println!("cargo:rerun-if-changed={}", common.join("refs").display());
        }
    }
    println!("cargo:rustc-env=GOOARCHY_COMMON_BUILD_COMMIT={commit}");
}
