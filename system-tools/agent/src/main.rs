use common::{Failure, run};
use serde_json::{Value, json};
use std::env;
use std::fs::{self, File, OpenOptions};
use std::io::{ErrorKind, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const VERSION: u64 = 1;
const HELP: &str = "Usage: gooarchy agent show default|TOOL
       gooarchy agent set default|TOOL harness codex|claude|none
       gooarchy agent set default|TOOL model MODEL_ID|native [--for-harness HARNESS]
       gooarchy agent set default|TOOL permission ask|yolo [--confirm-yolo HARNESS]
       gooarchy agent clear default|TOOL harness|model|permission
       gooarchy agent clear TOOL
       gooarchy agent setup show|skip
       gooarchy agent setup apply HARNESS MODEL PERMISSION [--confirm-yolo HARNESS]

Settings belong to your account. Clearing a tool field follows the Gooarchy default.
Clearing a tool without naming a field makes all of its choices follow the Gooarchy default.
Shared YOLO allows tools using that harness to run without asking for approval.
Use --confirm-yolo HARNESS only if you want that scope (or the named tool's scope for an override).
";

fn main() -> ExitCode {
    if common::report_version_if_requested("gooarchy-agent") {
        return ExitCode::SUCCESS;
    }
    run("gooarchy agent", entry)
}

fn entry() -> Result<(), Failure> {
    let args: Vec<String> = env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    if let ["setup", rest @ ..] = args.as_slice() {
        return setup(rest);
    }
    let (command, scope, field, value, expected_harness) = match args.as_slice() {
        [] | ["--help" | "-h"] => {
            print!("{HELP}");
            return Ok(());
        }
        ["show", scope] => ("show", *scope, "", "", None),
        ["clear", scope] if *scope != "default" => ("clear", *scope, "", "", None),
        ["clear", scope, field] => ("clear", *scope, *field, "", None),
        ["set", scope, field, value] => ("set", *scope, *field, *value, None),
        [
            "set",
            scope,
            "permission",
            "yolo",
            "--confirm-yolo",
            harness,
        ] => ("set", *scope, "permission", "yolo", Some(*harness)),
        ["set", scope, "model", value, "--for-harness", harness] => {
            ("set", *scope, "model", *value, Some(*harness))
        }
        _ => return failure("Run 'gooarchy agent --help' for settings commands."),
    };
    if !valid_scope(scope)
        || (command != "show"
            && args.len() != 2
            && !matches!(field, "harness" | "model" | "permission"))
    {
        return failure("Choose a tool and one of: harness, model, permission.");
    }

    let dir = config_dir()?;
    let path = dir.join("agent.json");
    let update = command != "show" || scope == "ask";
    let _lock = if update { Some(lock(&dir)?) } else { None };
    let mut settings = load(&path)?;
    let migrated = scope == "ask" && migrate_ask(&mut settings, &dir.join("ask.json"))?;
    if command == "set" {
        set(&mut settings, scope, field, value, expected_harness)?;
    } else if command == "clear" {
        if let Some(fields) = scope_values_mut(&mut settings, scope).as_object_mut() {
            if field.is_empty() {
                fields.clear();
            } else {
                fields.remove(field);
            }
        }
    }
    if command != "show" || migrated {
        save(&path, &settings)?;
    }
    println!("{}", resolve(&settings, scope));
    Ok(())
}

fn setup(args: &[&str]) -> Result<(), Failure> {
    let (apply, skip) = match args {
        ["show"] => (None, false),
        ["skip"] => (None, true),
        ["apply", harness, model, mode] => (Some((*harness, *model, *mode, None)), false),
        ["apply", harness, model, "yolo", "--confirm-yolo", confirmed] => {
            (Some((*harness, *model, "yolo", Some(*confirmed))), false)
        }
        _ => return failure("Run 'gooarchy agent --help' for setup commands."),
    };
    let dir = config_dir()?;
    let _lock = lock(&dir)?;
    let skipped = dir.join("agent-setup-skipped.json");
    let path = dir.join("agent.json");
    let done = || println!("{}", json!({"version": VERSION, "done": true}));
    if read(&skipped, "Gooarchy setup completion")?.is_some() {
        done();
        return Ok(());
    }
    if skip {
        // Skipping leaves all settings bytes alone, including malformed settings.
        save(&skipped, &json!({"version": VERSION}))?;
        done();
        return Ok(());
    }
    let mut shared = load(&path)?;
    if shared.get("firstLogin").and_then(Value::as_u64) == Some(VERSION) {
        done();
        return Ok(());
    }
    if let Some((harness, model, mode, confirmed)) = apply {
        set(&mut shared, "default", "harness", harness, None)?;
        if harness == "none" {
            if model != "native" || mode != "ask" {
                return failure("Choose a harness before configuring a model or full access.");
            }
            scope_values_mut(&mut shared, "default")
                .as_object_mut()
                .expect("validated shared settings")
                .remove("model");
        } else {
            set(&mut shared, "default", "model", model, Some(harness))?;
        }
        set(&mut shared, "default", "permission", mode, confirmed)?;
        // Completion and the selected defaults become visible in one rename.
        shared["firstLogin"] = json!(VERSION);
        save(&path, &shared)?;
        done();
        return Ok(());
    }

    // Preview Ask's migration in memory. The initial prompt, closing it, and
    // skipping must never materialize an override or overwrite legacy settings.
    let warning = match migrate_ask(&mut shared, &dir.join("ask.json")) {
        Ok(_) => None,
        Err(error) => Some(error.to_string()),
    };
    let mut effective = resolve(&shared, "ask");
    effective["done"] = json!(false);
    effective["warning"] = json!(warning);
    println!("{effective}");
    Ok(())
}

fn failure<T>(message: &str) -> Result<T, Failure> {
    Err(Failure::new(message))
}

fn valid_scope(scope: &str) -> bool {
    !scope.is_empty()
        && scope
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
}

fn valid_harness(value: &str) -> bool {
    matches!(value, "codex" | "claude")
}

fn valid_model(value: &str) -> bool {
    !value.is_empty() && value.bytes().all(|c| c.is_ascii_graphic())
}

fn config_dir() -> Result<PathBuf, Failure> {
    if let Some(path) = env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
    {
        return Ok(path.join("gooarchy"));
    }
    env::var_os("HOME")
        .filter(|value| !value.is_empty())
        .map(|path| PathBuf::from(path).join(".config/gooarchy"))
        .ok_or_else(|| Failure::new("Cannot find your Gooarchy settings directory."))
}

fn lock(dir: &Path) -> Result<File, Failure> {
    let error = |_| Failure::new("Could not open your Gooarchy agent settings for update.");
    fs::create_dir_all(dir).map_err(error)?;
    let file = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(dir.join(".agent.lock"))
        .map_err(error)?;
    file.lock().map_err(error)?;
    Ok(file)
}

fn read(path: &Path, name: &str) -> Result<Option<Value>, Failure> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == ErrorKind::NotFound => {
            // A dangling settings symlink is unreadable, rather than a fresh profile.
            if fs::symlink_metadata(path).is_ok() {
                return Err(Failure::new(format!(
                    "Could not read {name}. Repair it before starting an agent."
                )));
            }
            return Ok(None);
        }
        Err(_) => {
            return Err(Failure::new(format!(
                "Could not read {name}. Repair it before starting an agent."
            )));
        }
    };
    serde_json::from_slice::<Value>(&bytes)
        .ok()
        .filter(Value::is_object)
        .map(Some)
        .ok_or_else(|| {
            Failure::new(format!(
                "{name} is malformed. Repair it before starting an agent."
            ))
        })
}

fn load(path: &Path) -> Result<Value, Failure> {
    let Some(settings) = read(path, "Gooarchy agent settings")? else {
        return Ok(json!({"version": VERSION, "default": {}, "overrides": {}}));
    };
    if settings["version"].as_u64() != Some(VERSION) {
        return failure("Gooarchy agent settings use an unsupported version.");
    }
    if !valid_preferences(&settings["default"])
        || !settings["overrides"].as_object().is_some_and(|tools| {
            tools.iter().all(|(tool, fields)| {
                tool != "default" && valid_scope(tool) && valid_preferences(fields)
            })
        })
        || settings
            .get("askMigration")
            .is_some_and(|marker| marker.as_u64() != Some(VERSION))
    {
        return failure(
            "Gooarchy agent settings are malformed. Repair them before starting an agent.",
        );
    }
    Ok(settings)
}

fn valid_preferences(fields: &Value) -> bool {
    let Some(fields) = fields.as_object() else {
        return false;
    };
    fields.iter().all(|(field, value)| match field.as_str() {
        "harness" => value.is_null() || value.as_str().is_some_and(valid_harness),
        "model" => {
            value["harness"].as_str().is_some_and(valid_harness)
                && (value.get("id").is_some_and(Value::is_null)
                    || value["id"].as_str().is_some_and(valid_model))
        }
        "permission" => match value["mode"].as_str() {
            Some("ask") => true,
            Some("yolo") => value["harness"].as_str().is_some_and(valid_harness),
            _ => false,
        },
        _ => false,
    })
}

fn save(path: &Path, settings: &Value) -> Result<(), Failure> {
    // The account lock ensures only one writer uses the staging path. A stale
    // stage after interruption cannot replace the last committed settings.
    let stage = path.with_file_name(format!(
        ".{}.new",
        path.file_name().unwrap().to_string_lossy()
    ));
    let _ = fs::remove_file(&stage);
    let result = (|| -> std::io::Result<()> {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&stage)?;
        serde_json::to_writer_pretty(&mut file, settings)?;
        file.write_all(b"\n")?;
        file.sync_all()?;
        fs::rename(&stage, path)?;
        File::open(path.parent().expect("settings directory"))?.sync_all()
    })();
    if result.is_err() {
        let _ = fs::remove_file(stage);
        return failure("Could not save Gooarchy agent settings.");
    }
    Ok(())
}

fn scope_values_mut<'a>(settings: &'a mut Value, scope: &str) -> &'a mut Value {
    if scope == "default" {
        &mut settings["default"]
    } else {
        settings["overrides"]
            .as_object_mut()
            .expect("validated overrides")
            .entry(scope)
            .or_insert_with(|| json!({}))
    }
}

fn migrate_ask(settings: &mut Value, legacy_path: &Path) -> Result<bool, Failure> {
    if settings.get("askMigration").is_some() {
        return Ok(false);
    }
    let Some(legacy) = read(legacy_path, "Legacy Ask settings")? else {
        // Mark even a fresh profile once. Later Ask-only UI preferences are
        // not a legacy profile, and must not create agent overrides.
        settings["askMigration"] = json!(VERSION);
        return Ok(true);
    };
    // A new launcher can save typography or scroll settings even while the
    // separate agent preferences need repair. That file is not legacy.
    if legacy["launcherPreferencesVersion"].as_u64() == Some(1)
        && ["agent", "model", "permissionMode"]
            .iter()
            .all(|field| legacy.get(field).is_none())
    {
        settings["askMigration"] = json!(VERSION);
        return Ok(true);
    }
    let agent = legacy.get("agent").map(Value::as_str).unwrap_or(Some(""));
    let model = legacy.get("model").map(Value::as_str).unwrap_or(Some(""));
    let mode = legacy
        .get("permissionMode")
        .map(Value::as_str)
        .unwrap_or(Some("permission"));
    let (Some(agent), Some(model), Some("permission" | "yolo")) = (agent, model, mode) else {
        return failure(
            "Legacy Ask agent settings are malformed. Repair them before starting an agent.",
        );
    };
    if (!agent.is_empty() && !valid_harness(agent)) || (!model.is_empty() && !valid_model(model)) {
        return failure(
            "Legacy Ask contains an invalid harness or model. Repair it before starting an agent.",
        );
    }

    let ask = scope_values_mut(settings, "ask")
        .as_object_mut()
        .expect("validated Ask settings");
    ask.entry("harness").or_insert_with(|| {
        if agent.is_empty() {
            Value::Null
        } else {
            json!(agent)
        }
    });
    if !agent.is_empty() {
        ask.entry("model").or_insert_with(
            || json!({"harness": agent, "id": (!model.is_empty()).then_some(model)}),
        );
    }
    ask.entry("permission").or_insert_with(|| {
        if mode == Some("yolo") && !agent.is_empty() {
            json!({"mode": "yolo", "harness": agent})
        } else {
            json!({"mode": "ask"})
        }
    });
    settings["askMigration"] = json!(VERSION);
    Ok(true)
}

fn set(
    settings: &mut Value,
    scope: &str,
    field: &str,
    value: &str,
    expected_harness: Option<&str>,
) -> Result<(), Failure> {
    let effective = resolve(settings, scope);
    let harness = effective["harness"]["value"].as_str();
    if expected_harness.is_some() && expected_harness != harness {
        return failure("The selected harness changed. Review the current settings and try again.");
    }
    let stored = match (field, value) {
        ("harness", "none") => Value::Null,
        ("harness", harness) if valid_harness(harness) => json!(harness),
        ("model", model) if valid_model(model) => {
            let harness =
                harness.ok_or_else(|| Failure::new("Choose a harness before setting a model."))?;
            json!({"harness": harness, "id": (model != "native").then_some(model)})
        }
        ("permission", "ask") => json!({"mode": "ask"}),
        ("permission", "yolo") if expected_harness.is_some() => {
            let harness =
                harness.ok_or_else(|| Failure::new("Choose a harness before enabling YOLO."))?;
            json!({"mode": "yolo", "harness": harness})
        }
        ("permission", "yolo") => {
            return failure(
                "YOLO runs tools without asking. Use --confirm-yolo with the currently selected harness to approve it for that scope.",
            );
        }
        _ => return failure("That setting value is unsupported. Run 'gooarchy agent --help'."),
    };
    scope_values_mut(settings, scope)[field] = stored;
    Ok(())
}

fn resolve(settings: &Value, scope: &str) -> Value {
    let shared = &settings["default"];
    let tool = &settings["overrides"][scope];
    let (harness, harness_source) = if let Some(harness) = tool.get("harness") {
        (harness, "tool")
    } else if let Some(harness) = shared.get("harness") {
        (harness, "shared")
    } else {
        (&Value::Null, "baseline")
    };

    // A tool without its own harness follows the shared settings. A model or YOLO
    // it once chose for another harness must not hide the shared choice.
    let applies = |choice: &&Value| tool.get("harness").is_some() || choice["harness"] == *harness;
    let tool_model = tool.get("model").filter(applies);
    let tool_permission = tool
        .get("permission")
        .filter(|mode| mode["mode"] == "ask" || applies(mode));
    let (model, model_source, inactive_model) = match (tool_model, shared.get("model")) {
        (Some(model), _) if model["harness"] == *harness => (&model["id"], "tool", false),
        (Some(_), _) => (&Value::Null, "baseline", true),
        (None, Some(model)) if model["harness"] == *harness => (&model["id"], "shared", false),
        (None, Some(_)) => (&Value::Null, "baseline", true),
        _ => (&Value::Null, "baseline", false),
    };

    let (permission, permission_source, inactive_permission) =
        match (tool_permission, shared.get("permission")) {
            (Some(mode), _) if mode["mode"] == "ask" || mode["harness"] == *harness => (
                mode["mode"].as_str().expect("validated mode"),
                "tool",
                false,
            ),
            (Some(_), _) => ("ask", "baseline", true),
            (None, Some(mode)) if mode["mode"] == "ask" => ("ask", "shared", false),
            (None, Some(mode)) if mode["harness"] == *harness && shared["harness"] == *harness => {
                ("yolo", "shared", false)
            }
            (None, Some(_)) => ("ask", "baseline", true),
            _ => ("ask", "baseline", false),
        };
    json!({
        "version": VERSION,
        "harness": {"value": harness, "source": harness_source},
        "model": {"value": model, "source": model_source, "inactive": inactive_model},
        "permission": {"value": permission, "source": permission_source, "inactive": inactive_permission}
    })
}
