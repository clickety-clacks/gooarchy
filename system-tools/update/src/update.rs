use common::Failure;
use std::env;
use std::ffi::OsStr;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, BufRead, Read, Write};
use std::path::PathBuf;
use std::process::{Child, Command, ExitCode, ExitStatus, Output, Stdio};

const MINIMUM_FREE_BYTES: u64 = 10 * 1024 * 1024 * 1024;
const PACMAN_LOG: &str = "/var/log/pacman.log";

pub fn run_locked() -> ExitCode {
    match lock_and_run() {
        Ok(status) => exit_status(status),
        Err(error) => fail(error),
    }
}

pub fn run_inhibited() -> ExitCode {
    match inhibit_and_run() {
        Ok(status) => exit_status(status),
        Err(error) => fail(error),
    }
}

pub fn run_headless() -> ExitCode {
    let result = (|| {
        let _lock = acquire_headless_lock()?;
        let _inhibitor = acquire_headless_inhibitor()?;
        run_update(&mut io::empty(), &mut io::stdout().lock(), true)
    })();
    result.map_or_else(fail, |_| ExitCode::SUCCESS)
}

fn acquire_headless_lock() -> Result<File, Failure> {
    // File::try_lock uses flock on Linux, so this contends with the desktop updater.
    let lock = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .open(lock_path()?)
        .map_err(|error| Failure::new(format!("cannot open the update lock: {error}")))?;
    match lock.try_lock() {
        Ok(()) => Ok(lock),
        Err(TryLockError::WouldBlock) => {
            Err(Failure::new("another Gooarchy update is already running"))
        }
        Err(TryLockError::Error(error)) => Err(Failure::new(format!(
            "cannot acquire the update lock: {error}"
        ))),
    }
}

// Only the fixed pipe reader is elevated. The updater and all user-owned
// source and AUR work remain in the caller's process and environment.
struct HeadlessInhibitor(Child);

impl Drop for HeadlessInhibitor {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.wait();
    }
}

fn acquire_headless_inhibitor() -> Result<HeadlessInhibitor, Failure> {
    let child = Command::new("/usr/bin/sudo")
        .args([
            "-n",
            "-u",
            "root",
            "--",
            "/usr/bin/systemd-inhibit",
            "--what=sleep",
            "--why=Gooarchy system update",
            "--mode=block",
            "--",
            "/usr/bin/sh",
            "-c",
            "printf ready; exec /usr/bin/cat >/dev/null",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|error| {
            Failure::new(format!(
                "cannot start the headless sleep inhibitor: {error}"
            ))
        })?;
    let mut inhibitor = HeadlessInhibitor(child);
    let mut ready = [0; 5];
    // The helper starts only after logind grants the inhibitor.
    let mut stdout = inhibitor.0.stdout.take().expect("piped inhibitor output");
    if stdout.read_exact(&mut ready).is_err() || &ready != b"ready" {
        return Err(Failure::new(
            "headless updates require passwordless sudo and a working sleep inhibitor; no packages were changed",
        ));
    }
    Ok(inhibitor)
}

pub fn pacman_guard() -> ExitCode {
    if env::var_os("GOOARCHY_UPDATE").as_deref() == Some(OsStr::new("1")) {
        ExitCode::SUCCESS
    } else {
        fail(Failure::new(
            "a Wayfire upgrade needs its matching Scottland package; run 'gooarchy update' so both are updated together",
        ))
    }
}

pub fn run_update(
    input: &mut impl BufRead,
    output: &mut impl Write,
    headless: bool,
) -> Result<(), Failure> {
    require_commands(&[
        "pacman",
        "sudo",
        "env",
        "flock",
        "systemd-inhibit",
        "df",
        "findmnt",
    ])?;
    let free = root_free_bytes()?;
    if free < MINIMUM_FREE_BYTES {
        return Err(Failure::new(format!(
            "the root filesystem has {} bytes free; Gooarchy update needs at least 10 GiB before it can take a safety snapshot",
            free
        )));
    }

    let before = versions()?;
    let local_scottland = before.scottland.is_some() && local_scottland_selected()?;
    let local_scottland_source = if local_scottland {
        Some(saved_local_scottland_source()?)
    } else {
        None
    };
    writeln!(
        output,
        "Update Arch packages, installed AUR/git packages and Gooarchy."
    )?;
    writeln!(
        output,
        "{}",
        if local_scottland {
            "Reason: preserve the installed Wayfire and Scottland archives, update Arch packages, then rebuild Scottland from its configured local source pin. If the update or rebuild fails, restore the prior pair."
        } else {
            "Reason: apply the current package updates and rebuild foreign Git packages against the updated system."
        }
    )?;
    writeln!(
        output,
        "Undo: on Btrfs, restore the pre-update snapshot shown below; on other filesystems, reinstall prior package archives from the pacman cache when available."
    )?;
    if !headless {
        write!(output, "Continue? [y/N] ")?;
        output.flush()?;
        if !confirmed(input)? {
            writeln!(output, "Update cancelled; no package changes were made.")?;
            return Ok(());
        }
    }

    // Capture both archives before source refresh or the rebuild can clean its cache.
    let recovery = if local_scottland {
        Some(preserve_desktop_packages(&before)?)
    } else {
        None
    };
    let snapshot = take_snapshot(output)?;
    if let Some(id) = snapshot {
        writeln!(
            output,
            "Undo this update with: gooarchy boot snapshot restore {id} (then restart)."
        )?;
    }
    let log_start = fs::metadata(PACMAN_LOG).map(|metadata| metadata.len()).ok();

    // Refresh the adopted source checkout before pacman can move Wayfire past the
    // installed local Scottland package's exact dependency.
    run_tool("gooarchy-source", &["update"])?;
    pacman(headless, &["-Sy", "--needed", "archlinux-keyring"])?;
    let rebuild_scottland = if let Some(archives) = recovery.as_ref() {
        update_local_desktop(
            || {
                pacman(headless, &["-Syu", "--nodeps", "--ignore", "scottland"])?;
                let changed = before.wayfire != package_version("wayfire")?;
                if changed {
                    rebuild_local_scottland(local_scottland_source.as_ref().ok_or_else(|| {
                        Failure::new("Scottland's saved local source pin is unavailable")
                    })?)?;
                }
                Ok(changed)
            },
            || restore_desktop_packages(archives, &before, headless),
        )?
    } else {
        if before.scottland.is_some() {
            pacman(headless, &["-Syu", "gooarchy/scottland"])?;
        } else {
            pacman(headless, &["-Syu"])?;
        }
        before.wayfire != package_version("wayfire")?
    };
    run_software_aur_update(rebuild_scottland && !local_scottland, local_scottland)?;

    let after = versions()?;
    report_versions(&before, &after, output)?;
    if before.wayfire != after.wayfire || before.scottland != after.scottland {
        writeln!(
            output,
            "Log out of Wayfire and log in again to start the updated compositor and Scottland."
        )?;
    }
    if before.linux != after.linux {
        writeln!(
            output,
            "The installed Linux kernel changed; restart the system to use it."
        )?;
    }
    if let Some(log_start) = log_start {
        match new_pacman_log(log_start) {
            Ok(log) if initramfs_failed(&log) => {
                writeln!(
                    output,
                    "Warning: pacman logged an initramfs generation error. Review /var/log/pacman.log before restarting."
                )?;
            }
            Ok(_) => {}
            Err(_) => {
                writeln!(
                    output,
                    "Could not check the new pacman log entries for initramfs errors; review /var/log/pacman.log."
                )?;
            }
        }
    } else {
        writeln!(
            output,
            "Could not record the pacman log position; review /var/log/pacman.log for initramfs errors."
        )?;
    }
    if before.wayfire == after.wayfire && before.scottland == after.scottland {
        writeln!(
            output,
            "No Wayfire or Scottland version change was detected; log out and back in only if you want to restart the current session."
        )?;
    }
    if after.gooarchy.is_some() && after.gooarchy != before.gooarchy {
        // The package hook receives the new source during the transaction. With
        // local edits it leaves the active build in place until source update merges it.
        run_tool("gooarchy-source", &["update"]).map_err(|error| {
            Failure::new(format!(
                "package updates completed, but the new Gooarchy tool source was not applied: {error}. Run 'gooarchy source status' to see what remains pending. Follow https://github.com/clickety-clacks/gooarchy/blob/main/docs/update.md#recover-a-source-update for conflict or build recovery."
            ))
        })?;
    }
    writeln!(output, "Gooarchy update completed.")?;
    Ok(())
}

fn lock_and_run() -> Result<ExitStatus, Failure> {
    let executable = env::current_exe()
        .map_err(|error| Failure::new(format!("cannot locate gooarchy-update: {error}")))?;
    let lock = lock_path()?;
    Command::new("flock")
        .args(["--nonblock", "--conflict-exit-code", "75"])
        .arg(lock)
        .arg(executable)
        .arg("--locked")
        .status()
        .map_err(|error| Failure::new(format!("cannot start the update lock: {error}")))
}

fn lock_path() -> Result<PathBuf, Failure> {
    let uid = Command::new("id")
        .arg("-u")
        .output()
        .map_err(|error| Failure::new(format!("cannot determine the current user ID: {error}")))?;
    if !uid.status.success() {
        return Err(Failure::new(
            "cannot determine the current user ID for the update lock",
        ));
    }
    let uid = String::from_utf8_lossy(&uid.stdout).trim().to_owned();
    let directory = env::var_os("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(env::temp_dir);
    Ok(directory.join(format!("gooarchy-update-{uid}.lock")))
}

fn inhibit_and_run() -> Result<ExitStatus, Failure> {
    let executable = env::current_exe()
        .map_err(|error| Failure::new(format!("cannot locate gooarchy-update: {error}")))?;
    Command::new("systemd-inhibit")
        .args([
            "--what=sleep",
            "--why=Gooarchy system update",
            "--mode=block",
            "--",
        ])
        .arg(executable)
        .arg("--inhibited")
        .status()
        .map_err(|error| {
            Failure::new(format!(
                "cannot hold a sleep inhibitor for the update: {error}"
            ))
        })
}

fn exit_status(status: ExitStatus) -> ExitCode {
    if status.success() {
        return ExitCode::SUCCESS;
    }
    if status.code() == Some(75) {
        return fail(Failure::new("another Gooarchy update is already running"));
    }
    ExitCode::from(status.code().unwrap_or(1).clamp(1, 255) as u8)
}

fn fail(error: Failure) -> ExitCode {
    eprintln!("gooarchy-update: {error}");
    ExitCode::from(error.code)
}

fn require_commands(commands: &[&str]) -> Result<(), Failure> {
    let missing: Vec<&str> = commands
        .iter()
        .copied()
        .filter(|command| common::command::find(command).is_none())
        .collect();
    if missing.is_empty() {
        Ok(())
    } else {
        Err(Failure::new(format!(
            "required update command(s) are missing: {}",
            missing.join(", ")
        )))
    }
}

fn root_free_bytes() -> Result<u64, Failure> {
    let output = Command::new("df")
        .args(["--output=avail", "--block-size=1", "/"])
        .output()
        .map_err(|error| Failure::new(format!("cannot check free space on /: {error}")))?;
    if !output.status.success() {
        return Err(Failure::new(
            "cannot check free space on the root filesystem",
        ));
    }
    parse_available_bytes(&String::from_utf8_lossy(&output.stdout))
        .ok_or_else(|| Failure::new("could not read the available bytes on the root filesystem"))
}

fn parse_available_bytes(output: &str) -> Option<u64> {
    output
        .lines()
        .rev()
        .find_map(|line| line.trim().parse().ok())
}

fn confirmed(input: &mut impl BufRead) -> Result<bool, Failure> {
    let mut answer = String::new();
    input.read_line(&mut answer)?;
    Ok(matches!(
        answer.trim().to_ascii_lowercase().as_str(),
        "y" | "yes"
    ))
}

fn take_snapshot(output: &mut impl Write) -> Result<Option<u64>, Failure> {
    let filesystem = Command::new("findmnt")
        .args(["--noheadings", "--output", "FSTYPE", "--target", "/"])
        .output()
        .map_err(|error| Failure::new(format!("cannot identify the root filesystem: {error}")))?;
    if !filesystem.status.success() {
        return Err(Failure::new(
            "cannot identify the root filesystem before updating",
        ));
    }
    let fstype = String::from_utf8_lossy(&filesystem.stdout)
        .trim()
        .to_owned();
    if fstype != "btrfs" {
        writeln!(
            output,
            "No Btrfs snapshot was taken; snapshots need a Btrfs root (root is {fstype})."
        )?;
        return Ok(None);
    }

    run_tool("gooarchy-boot", &["snapshot", "take", "update"])?;
    let listed = run_tool_output("gooarchy-boot", &["snapshot", "list"])?;
    let id = parse_snapshot_list(&String::from_utf8_lossy(&listed.stdout))
        .into_iter()
        .filter(|(_, name)| name.starts_with("gooarchy-update-"))
        .max_by_key(|(id, _)| *id)
        .map(|(id, _)| id)
        .ok_or_else(|| Failure::new("the Btrfs snapshot was created, but its ID could not be read from gooarchy boot snapshot list"))?;
    Ok(Some(id))
}

fn parse_snapshot_list(output: &str) -> Vec<(u64, String)> {
    output
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let id = fields.next()?.parse().ok()?;
            let name = fields.next()?.to_owned();
            Some((id, name))
        })
        .collect()
}

#[derive(Default)]
struct Versions {
    wayfire: Option<String>,
    scottland: Option<String>,
    linux: Option<String>,
    gooarchy: Option<String>,
}

fn versions() -> Result<Versions, Failure> {
    Ok(Versions {
        wayfire: package_version("wayfire")?,
        scottland: package_version("scottland")?,
        linux: package_version("linux")?,
        gooarchy: package_version("gooarchy")?,
    })
}

fn package_version(package: &str) -> Result<Option<String>, Failure> {
    let output = Command::new("pacman")
        .args(["-Q", "--", package])
        .output()
        .map_err(|error| {
            Failure::new(format!("cannot query installed {package} version: {error}"))
        })?;
    if !output.status.success() {
        return Ok(None);
    }
    let text = String::from_utf8_lossy(&output.stdout);
    let fields: Vec<&str> = text.split_whitespace().collect();
    Ok(fields.get(1).map(|version| (*version).to_owned()))
}

fn report_versions(
    before: &Versions,
    after: &Versions,
    output: &mut impl Write,
) -> Result<(), Failure> {
    report_version("Wayfire", &before.wayfire, &after.wayfire, output)?;
    report_version("Scottland", &before.scottland, &after.scottland, output)?;
    report_version("Gooarchy", &before.gooarchy, &after.gooarchy, output)?;
    Ok(())
}

fn report_version(
    name: &str,
    before: &Option<String>,
    after: &Option<String>,
    output: &mut impl Write,
) -> Result<(), Failure> {
    match (before, after) {
        (Some(before), Some(after)) if before != after => {
            writeln!(output, "{name}: {before} → {after}")?
        }
        (None, Some(after)) => writeln!(output, "{name}: installed {after}")?,
        (Some(before), None) => writeln!(output, "{name}: no longer installed (was {before})")?,
        _ => {}
    }
    Ok(())
}

fn pacman_command(headless: bool, args: &[&str]) -> Command {
    let mut command = Command::new("sudo");
    if headless {
        command.arg("-n");
    }
    command.args(["--", "env", "GOOARCHY_UPDATE=1", "pacman"]);
    if headless && !args.contains(&"--noconfirm") {
        command.arg("--noconfirm");
    }
    command.args(args);
    command
}

fn pacman(headless: bool, args: &[&str]) -> Result<(), Failure> {
    let status = pacman_command(headless, args)
        .status()
        .map_err(|error| Failure::new(format!("cannot start pacman: {error}")))?;
    if status.success() {
        Ok(())
    } else {
        Err(Failure::new(format!("pacman failed with {status}")))
    }
}

// Only the local source path separates the Wayfire transaction from Scottland's
// rebuild. Any error in that interval must restore the pair, including a pacman
// post-transaction failure and an error after the rebuilt package was installed.
fn update_local_desktop(
    update: impl FnOnce() -> Result<bool, Failure>,
    restore: impl FnOnce() -> Result<(), Failure>,
) -> Result<bool, Failure> {
    match update() {
        Ok(changed) => Ok(changed),
        Err(error) => match restore() {
            Ok(()) => Err(Failure::new(format!(
                "{error}; restored the previous Wayfire and Scottland packages. The desktop was left on the working versions; the rest of the update was stopped."
            ))),
            Err(recovery) => Err(Failure::new(format!(
                "{error}; restoring the previous desktop packages also failed: {recovery}. Do not log out or restart until the saved packages have been restored."
            ))),
        },
    }
}

fn preserve_desktop_packages(before: &Versions) -> Result<Vec<PathBuf>, Failure> {
    let cache_dirs = Command::new("pacman-conf")
        .arg("CacheDir")
        .output()
        .map_err(|error| Failure::new(format!("cannot read pacman's package cache: {error}")))?;
    if !cache_dirs.status.success() {
        return Err(Failure::new(
            "cannot read pacman's package cache; no packages changed",
        ));
    }
    let mut directories: Vec<PathBuf> = String::from_utf8_lossy(&cache_dirs.stdout)
        .lines()
        .map(PathBuf::from)
        .collect();
    let saved = cache_home()?.join("gooarchy/update-recovery");
    directories.push(saved.clone());
    directories.push(cache_home()?.join("gooarchy/build/scottland/packaging/arch"));
    let mut archives = Vec::new();
    for (package, version) in [
        ("wayfire", &before.wayfire),
        ("scottland", &before.scottland),
    ] {
        let version = version.as_ref().ok_or_else(|| {
            Failure::new(format!(
                "cannot preserve {package}: it is not installed; no packages changed"
            ))
        })?;
        let mut found = None;
        for directory in &directories {
            let entries = match fs::read_dir(directory) {
                Ok(entries) => entries,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
                Err(error) => {
                    return Err(Failure::new(format!(
                        "cannot read {}: {error}",
                        directory.display()
                    )));
                }
            };
            for entry in entries {
                let path = entry?.path();
                let name = path.file_name().unwrap_or_default().to_string_lossy();
                if !name.starts_with(&format!("{package}-"))
                    || !name.contains(".pkg.tar")
                    || name.ends_with(".sig")
                {
                    continue;
                }
                // Query metadata: filenames alone do not establish name/version.
                let query = Command::new("pacman")
                    .args(["-Qp", "--"])
                    .arg(&path)
                    .output()?;
                if query.status.success()
                    && String::from_utf8_lossy(&query.stdout)
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        == [package, version.as_str()]
                {
                    found = Some(path);
                    break;
                }
            }
            if found.is_some() {
                break;
            }
        }
        archives.push(found.ok_or_else(|| Failure::new(format!(
            "the installed {package} {version} archive is missing. Put that exact package archive in pacman's CacheDir before retrying; no packages changed"
        )))?);
    }
    fs::create_dir_all(&saved)?;
    archives
        .into_iter()
        .map(|archive| {
            let destination = saved.join(
                archive
                    .file_name()
                    .ok_or_else(|| Failure::new("invalid package archive path"))?,
            );
            if archive == destination {
                return Ok(destination);
            }
            fs::copy(&archive, &destination)?;
            let signature = PathBuf::from(format!("{}.sig", archive.display()));
            if signature.is_file() {
                fs::copy(
                    signature,
                    PathBuf::from(format!("{}.sig", destination.display())),
                )?;
            }
            Ok(destination)
        })
        .collect()
}

fn restore_desktop_packages(
    archives: &[PathBuf],
    before: &Versions,
    headless: bool,
) -> Result<(), Failure> {
    let paths: Vec<String> = archives
        .iter()
        .map(|path| path.to_string_lossy().into_owned())
        .collect();
    let mut args = vec!["-U", "--noconfirm", "--"];
    args.extend(paths.iter().map(String::as_str));
    pacman(headless, &args).map_err(|error| {
        Failure::new(format!("{error}; recovery archives: {}", paths.join(", ")))
    })?;
    let restored = versions()?;
    if restored.wayfire != before.wayfire || restored.scottland != before.scottland {
        return Err(Failure::new(format!(
            "installed versions do not match the saved pair; recovery archives: {}",
            paths.join(", ")
        )));
    }
    Ok(())
}

fn tool_path(name: &str) -> Result<PathBuf, Failure> {
    let current = env::current_exe()
        .map_err(|error| Failure::new(format!("cannot locate Gooarchy's system tools: {error}")))?;
    let sibling = current
        .parent()
        .ok_or_else(|| Failure::new("cannot locate Gooarchy's system tools directory"))?
        .join(name);
    if sibling.is_file() {
        Ok(sibling)
    } else {
        Ok(PathBuf::from(name))
    }
}

fn run_tool(name: &str, args: &[&str]) -> Result<(), Failure> {
    let status = Command::new(tool_path(name)?)
        .args(args)
        .status()
        .map_err(|error| Failure::new(format!("cannot run {name}: {error}")))?;
    if status.success() {
        Ok(())
    } else {
        Err(Failure::new(format!("{name} failed with {status}")))
    }
}

fn run_tool_output(name: &str, args: &[&str]) -> Result<Output, Failure> {
    let output = Command::new(tool_path(name)?)
        .args(args)
        .stdin(Stdio::inherit())
        .stderr(Stdio::inherit())
        .output()
        .map_err(|error| Failure::new(format!("cannot run {name}: {error}")))?;
    if output.status.success() {
        Ok(output)
    } else {
        Err(Failure::new(format!(
            "{name} failed with {}",
            output.status
        )))
    }
}

fn local_scottland_selected() -> Result<bool, Failure> {
    let plan = gooarchy_state_dir()?.join("repository-plan.sh");
    let contents = match fs::read_to_string(&plan) {
        Ok(contents) => contents,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Err(Failure::new(
                "Gooarchy cannot determine Scottland's configured source because its saved package plan is missing; restore that plan before updating",
            ));
        }
        Err(error) => {
            return Err(Failure::new(format!(
                "cannot read Gooarchy's saved package plan: {error}"
            )));
        }
    };
    let selected = contents
        .lines()
        .find_map(|line| line.strip_prefix("GOOARCHY_BUILD_LOCAL_SCOTTLAND="))
        .ok_or_else(|| {
            Failure::new("Gooarchy's saved package plan has no Scottland source selection")
        })?;
    match selected {
        "1" => Ok(true),
        "0" => Ok(false),
        _ => Err(Failure::new(
            "Gooarchy's saved Scottland source selection is not recognized",
        )),
    }
}

struct ScottlandSource {
    repository: String,
    ref_kind: String,
    reference: String,
}

fn saved_local_scottland_source() -> Result<ScottlandSource, Failure> {
    let path = gooarchy_state_dir()?.join("builds.tsv");
    let contents = fs::read_to_string(&path).map_err(|error| {
        Failure::new(format!(
            "cannot read Scottland's saved local source record: {error}"
        ))
    })?;
    let record = contents
        .lines()
        .rev()
        .find(|line| line.split('\t').next() == Some("scottland"))
        .ok_or_else(|| Failure::new("Scottland has no saved local source record"))?;
    let fields: Vec<&str> = record.split('\t').collect();
    if fields.len() < 7 {
        return Err(Failure::new(
            "Scottland's saved local source record is incomplete; restore its pin before updating",
        ));
    }
    let source = ScottlandSource {
        repository: fields[1].to_owned(),
        ref_kind: fields[5].to_owned(),
        reference: fields[6].to_owned(),
    };
    if source.repository.is_empty()
        || source.reference.is_empty()
        || !matches!(source.ref_kind.as_str(), "tag" | "branch")
    {
        return Err(Failure::new(
            "Scottland's saved local source pin is invalid; restore its pin before updating",
        ));
    }
    Ok(source)
}

fn gooarchy_state_dir() -> Result<PathBuf, Failure> {
    Ok(state_home()?.join("gooarchy"))
}

fn state_home() -> Result<PathBuf, Failure> {
    if let Some(path) = env::var_os("XDG_STATE_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
    {
        return Ok(path);
    }
    Ok(user_home()?.join(".local/state"))
}

fn cache_home() -> Result<PathBuf, Failure> {
    if let Some(path) = env::var_os("XDG_CACHE_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
    {
        return Ok(path);
    }
    Ok(user_home()?.join(".cache"))
}

fn user_home() -> Result<PathBuf, Failure> {
    env::var_os("HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .ok_or_else(|| Failure::new("HOME must be set to an absolute path"))
}

fn rebuild_local_scottland(saved_source: &ScottlandSource) -> Result<(), Failure> {
    let update_source = Command::new(tool_path("gooarchy-source")?)
        .args(["edit", "update", "--path"])
        .output()
        .map_err(|error| {
            Failure::new(format!("cannot locate Gooarchy's source checkout: {error}"))
        })?;
    if !update_source.status.success() {
        return Err(Failure::new(format!(
            "gooarchy-source could not locate its update source (status {})",
            update_source.status
        )));
    }
    let tool_directory = PathBuf::from(String::from_utf8_lossy(&update_source.stdout).trim());
    if !tool_directory.is_absolute() {
        return Err(Failure::new(
            "gooarchy-source returned a non-absolute update source path",
        ));
    }
    let checkout = tool_directory
        .ancestors()
        .find(|path| path.join("install/packaging/scottland.sh").is_file())
        .ok_or_else(|| {
            Failure::new("Gooarchy's source checkout has no Scottland package build step")
        })?
        .to_path_buf();
    let state = gooarchy_state_dir()?;
    let install = checkout.join("install");
    let build = cache_home()?.join("gooarchy/build");
    fs::create_dir_all(&build).map_err(|error| {
        Failure::new(format!("cannot prepare the local build directory: {error}"))
    })?;
    let status = Command::new("bash")
        .args(["-eEo", "pipefail", "-c"])
        .arg("source \"$GOOARCHY_INSTALL/packaging/scottland.sh\"")
        .env("GOOARCHY_PATH", &checkout)
        .env("GOOARCHY_INSTALL", &install)
        .env("GOOARCHY_STATE", &state)
        .env("GOOARCHY_BUILD", &build)
        .env("GOOARCHY_INSTALL_LOG_FILE", state.join("install.log"))
        .env("GOOARCHY_SCOTTLAND_REPO", &saved_source.repository)
        .env("GOOARCHY_SCOTTLAND_REF_KIND", &saved_source.ref_kind)
        .env("GOOARCHY_SCOTTLAND_REF", &saved_source.reference)
        .status()
        .map_err(|error| {
            Failure::new(format!("cannot start the local Scottland rebuild: {error}"))
        })?;
    if status.success() {
        Ok(())
    } else {
        Err(Failure::new(format!(
            "local Scottland rebuild failed with {status}"
        )))
    }
}

fn run_software_aur_update(rebuild_scottland: bool, local_scottland: bool) -> Result<(), Failure> {
    let software = tool_path("gooarchy-software")?;
    let mut command = Command::new(software);
    command.args(["pkg", "aur", "__update"]);
    if rebuild_scottland {
        command.arg("scottland");
    }
    if local_scottland {
        command.arg("--local-scottland");
    }
    let status = command
        .status()
        .map_err(|error| Failure::new(format!("cannot start AUR package updates: {error}")))?;
    if status.success() {
        Ok(())
    } else {
        Err(Failure::new(format!(
            "AUR package updates failed with {status}"
        )))
    }
}

fn new_pacman_log(previous_len: u64) -> Result<String, Failure> {
    let bytes = fs::read(PACMAN_LOG).map_err(|error| Failure::new(error.to_string()))?;
    let start = usize::try_from(previous_len).unwrap_or(usize::MAX);
    let new_bytes = if start <= bytes.len() {
        &bytes[start..]
    } else {
        &bytes[..]
    };
    Ok(String::from_utf8_lossy(new_bytes).into_owned())
}

fn initramfs_failed(log: &str) -> bool {
    let lines: Vec<String> = log.lines().map(|line| line.to_ascii_lowercase()).collect();
    for index in 0..lines.len() {
        let from = index.saturating_sub(4);
        let to = (index + 5).min(lines.len());
        let context = lines[from..to].join(" ");
        let initramfs = context.contains("mkinitcpio") || context.contains("initramfs");
        let failure =
            context.contains("error") || context.contains("failed") || context.contains("failure");
        if initramfs && failure {
            return true;
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn headless_pacman_requires_noninteractive_sudo_and_default_confirmations() {
        let desktop = pacman_command(false, &["-Syu"]);
        let headless = pacman_command(true, &["-Syu"]);
        assert!(
            desktop
                .get_args()
                .eq(["--", "env", "GOOARCHY_UPDATE=1", "pacman", "-Syu"])
        );
        assert!(headless.get_args().eq([
            "-n",
            "--",
            "env",
            "GOOARCHY_UPDATE=1",
            "pacman",
            "--noconfirm",
            "-Syu",
        ]));
        let recovery = pacman_command(true, &["-U", "--noconfirm", "--", "/cache/package"]);
        assert_eq!(
            recovery
                .get_args()
                .filter(|arg| *arg == "--noconfirm")
                .count(),
            1
        );
    }

    #[test]
    fn failed_upgrade_clone_build_or_install_restores_the_pair_and_stops() {
        for stage in [
            "pacman transaction",
            "source clone",
            "package build",
            "package install",
        ] {
            let restored = std::cell::Cell::new(false);
            let error = update_local_desktop(
                || Err(Failure::new(format!("{stage} failed"))),
                || {
                    restored.set(true);
                    Ok(())
                },
            )
            .unwrap_err();
            assert!(restored.get(), "{stage}");
            assert!(error.to_string().contains(stage));
            assert!(error.to_string().contains("left on the working versions"));
        }
    }

    #[test]
    fn successful_update_keeps_the_new_pair() {
        for changed in [false, true] {
            assert_eq!(
                update_local_desktop(
                    || Ok(changed),
                    || panic!("a successful update must not restore old packages"),
                )
                .unwrap(),
                changed
            );
        }
    }

    #[test]
    fn failed_recovery_does_not_claim_the_desktop_is_restored() {
        let error = update_local_desktop(
            || Err(Failure::new("build failed")),
            || Err(Failure::new("archive install failed")),
        )
        .unwrap_err()
        .to_string();
        assert!(error.contains("build failed"));
        assert!(error.contains("archive install failed"));
        assert!(!error.contains("left on the working versions"));
        assert!(error.contains("Do not log out"));
    }

    #[test]
    fn reads_df_available_bytes_without_accepting_headers_or_extra_fields() {
        assert_eq!(parse_available_bytes("Avail\n  123456\n"), Some(123456));
        assert_eq!(parse_available_bytes("Avail\n  123456 x\n"), None);
    }

    #[test]
    fn initramfs_errors_in_the_same_log_window_are_detected() {
        assert!(initramfs_failed(
            "[ALPM-SCRIPTLET] running mkinitcpio -P\n[ALPM-SCRIPTLET] ERROR: image generation failed\n"
        ));
        assert!(!initramfs_failed(
            "[ALPM-SCRIPTLET] running mkinitcpio -P\n[ALPM-SCRIPTLET] image generation completed\n"
        ));
        assert!(!initramfs_failed(
            "[ALPM] warning: package file was skipped\n"
        ));
    }

    #[test]
    fn the_update_prompt_requires_an_explicit_yes() {
        assert!(confirmed(&mut Cursor::new(b"yes\n".to_vec())).unwrap());
        assert!(confirmed(&mut Cursor::new(b"Y\n".to_vec())).unwrap());
        assert!(!confirmed(&mut Cursor::new(b"\n".to_vec())).unwrap());
    }

    #[test]
    fn snapshot_list_extracts_only_id_and_name_rows() {
        assert_eq!(
            parse_snapshot_list(
                "Gooarchy snapshots under /.snapshots:\n259\tgooarchy-update-123\n"
            ),
            [(259, "gooarchy-update-123".to_owned())]
        );
    }
}
