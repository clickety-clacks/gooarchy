use serde_json::{Value, json};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};
use std::time::{SystemTime, UNIX_EPOCH};

struct Profile(PathBuf);

impl Profile {
    fn new() -> Self {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let directory =
            std::env::temp_dir().join(format!("gooarchy-agent-{}-{nonce}", std::process::id()));
        fs::create_dir_all(directory.join("gooarchy")).unwrap();
        Self(directory)
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_gooarchy-agent"));
        command.env("XDG_CONFIG_HOME", &self.0).args(args);
        command
    }

    fn call(&self, args: &[&str]) -> Value {
        let output = self.command(args).output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        serde_json::from_slice(&output.stdout).unwrap()
    }

    fn rejected(&self, args: &[&str]) -> Output {
        let output = self.command(args).output().unwrap();
        assert!(!output.status.success());
        output
    }

    fn write(&self, name: &str, data: &str) {
        fs::write(self.0.join("gooarchy").join(name), data).unwrap();
    }

    fn read(&self, name: &str) -> String {
        fs::read_to_string(self.0.join("gooarchy").join(name)).unwrap()
    }
}

impl Drop for Profile {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn resolves_fields_independently_and_scopes_yolo_to_the_confirmed_harness() {
    let profile = Profile::new();
    let fresh = profile.call(&["show", "ask"]);
    assert_eq!(fresh["harness"]["value"], Value::Null);
    assert_eq!(fresh["permission"]["value"], "ask");
    profile.call(&["set", "default", "harness", "codex"]);
    profile.call(&["set", "default", "model", "codex-model"]);
    profile.rejected(&["set", "default", "permission", "yolo"]);
    profile.rejected(&[
        "set",
        "default",
        "permission",
        "yolo",
        "--confirm-yolo",
        "claude",
    ]);
    profile.call(&[
        "set",
        "default",
        "permission",
        "yolo",
        "--confirm-yolo",
        "codex",
    ]);
    let inherited = profile.call(&["show", "ask"]);
    assert_eq!(inherited["model"]["value"], "codex-model");
    assert_eq!(inherited["permission"]["value"], "yolo");

    let switched = profile.call(&["set", "ask", "harness", "claude"]);
    assert_eq!(switched["model"]["value"], Value::Null);
    assert_eq!(switched["permission"]["value"], "ask");
    profile.rejected(&[
        "set",
        "ask",
        "model",
        "codex-model",
        "--for-harness",
        "codex",
    ]);
    profile.call(&[
        "set",
        "ask",
        "model",
        "claude-model",
        "--for-harness",
        "claude",
    ]);
    profile.call(&[
        "set",
        "ask",
        "permission",
        "yolo",
        "--confirm-yolo",
        "claude",
    ]);
    let inactive = profile.call(&["clear", "ask", "harness"]);
    assert_eq!(inactive["model"]["value"], "codex-model");
    assert_eq!(inactive["model"]["source"], "shared");
    assert_eq!(
        inactive["permission"],
        json!({"value": "yolo", "source": "shared", "inactive": false})
    );

    let followed = profile.call(&["clear", "ask"]);
    assert_eq!(followed, profile.call(&["show", "another-tool"]));
    profile.rejected(&["clear", "default"]);

    let native = profile.call(&["set", "ask", "model", "native"]);
    assert_eq!(native["model"]["value"], Value::Null);
    assert_eq!(native["model"]["source"], "tool");
    let disabled = profile.call(&["set", "ask", "harness", "none"]);
    assert_eq!(
        disabled["harness"],
        json!({"value": null, "source": "tool"})
    );
    let another_tool = profile.call(&["show", "another-tool"]);
    assert_eq!(another_tool["model"]["value"], "codex-model");
    assert_eq!(another_tool["permission"]["value"], "yolo");
}

#[test]
fn migrates_only_ask_and_does_not_restore_cleared_fields() {
    let profile = Profile::new();
    let legacy = r#"{"agent":"claude","model":"old-model","permissionMode":"yolo","reasoningEffort":"high"}"#;
    profile.write("ask.json", legacy);
    profile.write(".agent.json.new", r#"{"interrupted":true}"#);
    profile.call(&["set", "default", "harness", "codex"]);
    let migrated = profile.call(&["show", "ask"]);
    assert_eq!(migrated["harness"]["value"], "claude");
    assert_eq!(migrated["model"]["value"], "old-model");
    assert_eq!(migrated["permission"]["value"], "yolo");
    assert_eq!(
        profile.call(&["show", "another-tool"])["permission"]["value"],
        "ask"
    );
    profile.call(&["clear", "ask", "permission"]);
    assert_eq!(profile.call(&["show", "ask"])["permission"]["value"], "ask");
    assert_eq!(profile.read("ask.json"), legacy);
    assert!(!profile.read("agent.json").contains("reasoningEffort"));
}

#[test]
fn migration_keeps_new_choices_and_safe_intentional_unset_values() {
    let profile = Profile::new();
    profile.write("agent.json", r#"{"version":1,"default":{"harness":"codex"},"overrides":{"ask":{"model":{"harness":"codex","id":"existing"}}}}"#);
    profile.write("ask.json", r#"{"agent":"","permissionMode":"yolo"}"#);
    let migrated = profile.call(&["show", "ask"]);
    assert_eq!(migrated["harness"]["value"], Value::Null);
    assert_eq!(migrated["permission"]["value"], "ask");
    assert_eq!(migrated["model"]["inactive"], true);
    let enabled = profile.call(&["clear", "ask", "harness"]);
    assert_eq!(enabled["model"]["value"], "existing");
}

#[test]
fn concurrent_edits_preserve_fields_and_invalid_files_remain_untouched() {
    let profile = Profile::new();
    profile.call(&["set", "default", "harness", "codex"]);
    let mut model = profile
        .command(&["set", "default", "model", "model-one"])
        .spawn()
        .unwrap();
    let mut policy = profile
        .command(&["set", "ask", "permission", "ask"])
        .spawn()
        .unwrap();
    assert!(model.wait().unwrap().success());
    assert!(policy.wait().unwrap().success());
    let resolved = profile.call(&["show", "ask"]);
    assert_eq!(resolved["model"]["value"], "model-one");
    assert_eq!(resolved["permission"]["source"], "tool");

    for invalid in ["[invalid", r#"{"version":2,"default":{},"overrides":{}}"#] {
        profile.write("agent.json", invalid);
        profile.rejected(&["show", "ask"]);
        profile.rejected(&["set", "default", "harness", "claude"]);
        assert_eq!(profile.read("agent.json"), invalid);
    }
    profile.write("agent.json", r#"{"version":1,"default":{},"overrides":{}}"#);
    profile.write("ask.json", "{malformed");
    profile.rejected(&["show", "ask"]);
    assert_eq!(profile.read("ask.json"), "{malformed");
    assert!(!profile.read("agent.json").contains("askMigration"));
}

#[test]
fn early_launcher_only_write_does_not_create_legacy_overrides_after_repair() {
    let profile = Profile::new();
    profile.write("agent.json", "{broken");
    profile.write(
        "ask.json",
        r#"{"launcherPreferencesVersion":1,"fontScale":1.25}"#,
    );
    profile.rejected(&["show", "ask"]);
    profile.write(
        "agent.json",
        r#"{"version":1,"default":{"harness":"codex"},"overrides":{}}"#,
    );
    assert_eq!(
        profile.call(&["show", "ask"])["harness"],
        json!({"source":"shared","value":"codex"})
    );
    assert!(profile.read("ask.json").contains("1.25"));
}

#[test]
fn first_login_preview_and_skip_keep_the_existing_settings_bytes() {
    let profile = Profile::new();
    let legacy = r#"{"agent":"claude","model":"current","permissionMode":"yolo"}"#;
    let shared = r#"{"version":1,"default":{"harness":"codex"},"overrides":{}}"#;
    profile.write("ask.json", legacy);
    profile.write("agent.json", shared);
    let preview = profile.call(&["setup", "show"]);
    assert_eq!(preview["done"], false);
    assert_eq!(preview["harness"]["value"], "claude");
    assert_eq!(preview["model"]["value"], "current");
    assert_eq!(preview["permission"]["value"], "yolo");
    assert_eq!(profile.read("agent.json"), shared);

    assert_eq!(profile.call(&["setup", "skip"])["done"], true);
    assert_eq!(profile.call(&["setup", "show"])["done"], true);
    profile.call(&["setup", "apply", "none", "native", "ask"]);
    assert_eq!(profile.read("agent.json"), shared);
    assert_eq!(profile.read("ask.json"), legacy);
}

#[test]
fn first_login_commits_defaults_and_completion_together_after_explicit_consent() {
    let profile = Profile::new();
    assert_eq!(
        profile.call(&["setup", "show"])["harness"]["value"],
        Value::Null
    );
    profile.rejected(&["setup", "apply", "codex", "model-id", "yolo"]);
    profile.rejected(&[
        "setup",
        "apply",
        "codex",
        "model-id",
        "yolo",
        "--confirm-yolo",
        "claude",
    ]);
    assert!(!profile.0.join("gooarchy/agent.json").exists());
    let result = profile.call(&[
        "setup",
        "apply",
        "codex",
        "model-id",
        "yolo",
        "--confirm-yolo",
        "codex",
    ]);
    assert_eq!(result["done"], true);
    let before = profile.read("agent.json");
    profile.call(&["setup", "apply", "claude", "native", "ask"]);
    assert_eq!(profile.read("agent.json"), before);
    let saved = profile.call(&["show", "other-tool"]);
    assert_eq!(saved["model"]["value"], "model-id");
    assert_eq!(saved["permission"]["value"], "yolo");
}

#[test]
fn first_login_preserves_overrides_and_retries_failed_persistence() {
    let profile = Profile::new();
    let shared = r#"{"version":1,"default":{},"overrides":{"ask":{"harness":"claude","permission":{"mode":"ask"}}}}"#;
    profile.write("agent.json", shared);
    let stage = profile.0.join("gooarchy/.agent.json.new");
    fs::create_dir(&stage).unwrap();
    profile.rejected(&["setup", "apply", "codex", "native", "ask"]);
    assert_eq!(profile.read("agent.json"), shared);
    assert_eq!(profile.call(&["setup", "show"])["done"], false);
    fs::remove_dir(stage).unwrap();
    profile.call(&["setup", "apply", "codex", "native", "ask"]);
    assert_eq!(
        profile.call(&["show", "other-tool"])["harness"]["value"],
        "codex"
    );
    assert_eq!(profile.call(&["show", "ask"])["harness"]["value"], "claude");
}
