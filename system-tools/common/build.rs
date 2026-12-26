use std::path::Path;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-env-changed=PRODUCT_SOURCE_BUILD_COMMIT");
    println!("cargo:rerun-if-changed=../../.git/HEAD");
    // A branch can advance without rewriting HEAD. Watch the ref storage by its
    // relative path so checkout and branch names never enter Cargo's line protocol.
    for storage in ["refs", "packed-refs", "reftable"] {
        let path = Path::new("../../.git").join(storage);
        if path.exists() {
            println!("cargo:rerun-if-changed={}", path.display());
        }
    }
    let output = Command::new("git")
        .current_dir("../..")
        .args(["rev-parse", "HEAD"])
        .output()
        .expect("git is required to identify the Gooarchy source commit");
    assert!(
        output.status.success(),
        "could not read the Gooarchy source commit"
    );
    let stdout = String::from_utf8(output.stdout).expect("git commit id is UTF-8");
    let commit = stdout.trim();
    assert!(
        commit.len() == 40 && commit.bytes().all(|byte| byte.is_ascii_hexdigit()),
        "git returned an invalid Gooarchy source commit"
    );
    println!("cargo:rustc-env=GOOARCHY_COMMON_BUILD_COMMIT={commit}");
}
