// Run the desktop CLI against the same command doubles in fast-check and locally.
#[test]
fn desktop_update() {
    let status = std::process::Command::new("python3")
        .arg(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/desktop_update.py"
        ))
        .env("UPDATE_BINARY", env!("CARGO_BIN_EXE_gooarchy-update"))
        .status()
        .expect("start the desktop update journeys");
    assert!(status.success(), "desktop update journeys failed: {status}");
}
