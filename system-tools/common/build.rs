use std::path::Path;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-env-changed=PRODUCT_SOURCE_BUILD_COMMIT");
    watch_revision(Path::new("../../.git"));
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

fn watch_revision(git: &Path) {
    let head = git.join("HEAD");
    println!("cargo:rerun-if-changed={}", head.display());
    let Ok(contents) = std::fs::read(head) else {
        // A linked checkout has a gitfile here. Cargo reruns for the missing HEAD.
        return;
    };
    let Some(reference) = contents.strip_prefix(b"ref: ") else {
        return;
    };
    if let Ok(name) = std::str::from_utf8(reference) {
        let name = name.strip_suffix('\n').unwrap_or(name);
        let loose = git.join(name);
        // Cargo trims trailing whitespace from paths in build-script output.
        if !name.ends_with(char::is_whitespace)
            && std::fs::read(&loose).is_ok_and(|value| !value.starts_with(b"ref: "))
        {
            println!("cargo:rerun-if-changed={}", loose.display());
            return;
        }
    }
    // Packed and indirect refs can move to loose storage. Use fixed paths
    // here so non-UTF-8 ref names also stay out of Cargo's line protocol.
    for storage in ["refs", "packed-refs", "reftable"] {
        let path = git.join(storage);
        if path.exists() {
            println!("cargo:rerun-if-changed={}", path.display());
        }
    }
}
