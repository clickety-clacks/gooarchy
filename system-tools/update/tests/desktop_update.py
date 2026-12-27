"""Exercise the desktop updater with a temporary package database and no elevated commands."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


TARGETS = ("wayfire", "scottland", "linux", "gooarchy")
QUERY = "pacman -Q -- "
ALL = QUERY + " ".join(TARGETS)
WAYFIRE = QUERY + "wayfire"
RESTORED = QUERY + "wayfire scottland"
LOCAL = "pacman -Syu --nodeps --ignore scottland --ignore scottland-sunlight"
SUNLIGHT = QUERY + "scottland-sunlight"
REPO = "pacman -Syu gooarchy/scottland"
SOURCE = "gooarchy-source update"
AUR = "gooarchy-software pkg aur __update"


class DesktopUpdate(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.bin = self.root / "bin"
        for directory in ("bin", "installed", "transaction", "archives", "state/gooarchy"):
            (self.root / directory).mkdir(parents=True)
        self.binary = self.bin / "gooarchy-update"
        shutil.copy2(os.environ["UPDATE_BINARY"], self.binary)
        fixture = Path(__file__).resolve().parent / "fixtures/update-command.sh"
        for name in ("systemd-inhibit", "df", "findmnt", "pacman", "pacman-conf",
                     "sudo", "gooarchy-software", "gooarchy-source"):
            (self.bin / name).symlink_to(fixture)
        for name in ("flock", "id", "env", "bash", "cat", "cp", "rm", "touch"):
            (self.bin / name).symlink_to(shutil.which(name))

        self.plan = self.root / "state/gooarchy/repository-plan.sh"
        self.plan.write_text("GOOARCHY_BUILD_LOCAL_SCOTTLAND=0\n")
        for target, version in zip(TARGETS, ("1", "2", "3", "4")):
            self.write(f"installed/{target}", f"{target} {version}")
        self.write("transaction/linux", "linux 3")

    def write(self, path, row):
        (self.root / path).write_text(row + "\n")

    def configure_local_desktop(self, sunlight=False):
        self.plan.write_text("GOOARCHY_BUILD_LOCAL_SCOTTLAND=1\n")
        self.write("state/gooarchy/builds.tsv", "scottland\tfixture/repo\t-\t-\t-\ttag\tv2")
        packages = [("wayfire", "1"), ("scottland", "2")]
        if sunlight:
            packages.append(("scottland-sunlight", "2"))
            self.write("installed/scottland-sunlight", "scottland-sunlight 2")
        for name, version in packages:
            self.write(f"archives/{name}-{version}.pkg.tar.zst", f"{name} {version}")
        install = self.root / "checkout/install/packaging"
        install.mkdir(parents=True)
        (install / "scottland.sh").write_text(
            'echo "rebuild $GOOARCHY_SCOTTLAND_REPO $GOOARCHY_SCOTTLAND_REF_KIND '
            '$GOOARCHY_SCOTTLAND_REF" >> "$HOME/calls"\n'
            'echo "scottland 5" > "$HOME/installed/scottland"\n'
            # A local build replaces an installed Sunlight with the matching rebuilt companion.
            '[ ! -s "$HOME/installed/scottland-sunlight" ] || '
            'echo "scottland-sunlight 5" > "$HOME/installed/scottland-sunlight"\n'
            '[ -z "${FAIL_AFTER_INSTALL:-}" ] || exit 1\n'
        )

    def update(self, answer="yes", code=0, **options):
        proc = subprocess.run([self.binary], cwd=self.root, input=answer + "\n", text=True,
                              capture_output=True, timeout=15, env={
                                  "PATH": str(self.bin), "HOME": str(self.root),
                                  "XDG_STATE_HOME": str(self.root / "state"),
                                  "XDG_CACHE_HOME": str(self.root / "cache"),
                                  "XDG_RUNTIME_DIR": str(self.root), **options,
                              })
        calls = self.root / "calls"
        self.calls = calls.read_text().splitlines() if calls.exists() else []
        # Keep every version observation and the stages it must bracket.
        self.stages = [line for line in self.calls if line.startswith(
            (QUERY, "pacman -Syu", "pacman -U", "gooarchy-", "rebuild "))]
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr, self.calls))
        return proc.stdout + proc.stderr

    def test_unchanged_local_pair(self):
        self.configure_local_desktop()
        output = self.update()
        self.assertEqual(self.stages, [ALL, SUNLIGHT, SOURCE, LOCAL, WAYFIRE, AUR + " --local-scottland", ALL])
        self.assertIn("No Wayfire or Scottland version change", output)
        self.assertIn("Gooarchy update completed.", output)

    def test_changed_repo_pair_with_providers(self):
        self.write("installed/wayfire", "wayfire-git 1")
        self.write("transaction/wayfire", "wayfire-git 6")
        self.write("transaction/scottland", "scottland 5")
        self.write("transaction/linux", "linux 7")
        output = self.update()
        self.assertEqual(self.stages, [ALL, SOURCE, REPO, WAYFIRE, AUR + " scottland", ALL])
        for notice in ("Wayfire: 1 → 6", "Scottland: 2 → 5", "Log out of Wayfire", "kernel changed"):
            self.assertIn(notice, output)

    def missing_scottland(self, provider=None, retries=()):
        self.plan.unlink()
        (self.root / "installed/scottland").unlink()
        if provider:
            target, version = provider
            self.write(f"installed/{target}", f"{target}-custom {version}")
        self.write("transaction/scottland", "scottland 5")
        sample = [ALL] + [QUERY + name for name in retries]
        output = self.update()
        self.assertEqual(self.stages, [*sample, SOURCE, "pacman -Syu", WAYFIRE, AUR, ALL])
        self.assertIn("Scottland: installed 5", output)
        self.assertNotIn("kernel changed", output)
        self.assertNotIn("Gooarchy:", output)

    def test_missing_target_keeps_named_rows_without_requery(self):
        self.missing_scottland()

    def test_partial_provider_result_falls_back_to_single_targets(self):
        self.missing_scottland(provider=("linux", "3"), retries=("scottland", "linux"))

    def test_scottland_provider_accounts_for_last_row_with_kernel_missing(self):
        (self.root / "installed/linux").unlink()
        (self.root / "transaction/linux").unlink()
        self.write("installed/scottland", "scottland-git 2")
        self.write("transaction/scottland", "scottland-git 5")
        output = self.update()
        sample = [ALL, QUERY + "scottland"]
        self.assertEqual(self.stages, [*sample, SOURCE, REPO, WAYFIRE, AUR, *sample])
        self.assertIn("Scottland: 2 → 5", output)
        self.assertIn("Log out of Wayfire", output)
        self.assertNotIn("kernel changed", output)

    def failed_local_upgrade(self, restore, diagnosis, pair):
        self.configure_local_desktop()
        self.write("transaction/wayfire", "wayfire 6")
        output = self.update(code=1, FAIL_SYU="1", **restore)
        saved = self.root / "cache/gooarchy/update-recovery"
        archives = [saved / "wayfire-1.pkg.tar.zst", saved / "scottland-2.pkg.tar.zst"]
        restore_call = "pacman -U --noconfirm -- " + " ".join(map(str, archives))
        verification = [] if "FAIL_RESTORE" in restore else [RESTORED]
        self.assertEqual(self.stages, [ALL, SUNLIGHT, SOURCE, LOCAL, restore_call, *verification])
        self.assertEqual([path.read_text().strip() for path in archives], ["wayfire 1", "scottland 2"])
        self.assertEqual([(self.root / "installed" / target).read_text().strip()
                          for target in TARGETS[:2]], pair)
        self.assertIn("pacman failed with exit status: 8", output)
        self.assertIn(diagnosis, output)
        if restore:
            self.assertIn("Do not log out or restart", output)
            for archive in archives:
                self.assertIn(str(archive), output)
            self.assertNotIn("left on the working versions", output)

    def test_failed_transaction_restores_and_verifies_saved_archives(self):
        self.failed_local_upgrade({}, "left on the working versions", ["wayfire 1", "scottland 2"])

    def test_failed_transaction_and_failed_archive_install(self):
        self.failed_local_upgrade({"FAIL_RESTORE": "1"}, "pacman failed with exit status: 9",
                                  ["wayfire 6", "scottland 2"])

    def test_restore_returns_success_with_wrong_scottland(self):
        self.failed_local_upgrade({"MISMATCH": "1"}, "installed versions do not match",
                                  ["wayfire 1", "scottland wrong"])

    def changed_local(self, **failure):
        self.configure_local_desktop()
        self.write("transaction/wayfire", "wayfire 6")
        self.write("aur-package", "gooarchy 8")
        output = self.update(code=1, **failure)
        expected = [ALL, SUNLIGHT, SOURCE, LOCAL, WAYFIRE, "gooarchy-source edit update --path",
                    "rebuild fixture/repo tag v2", AUR + " --local-scottland"]
        if "PENDING" in failure:
            expected += [ALL, SOURCE]
            self.assertIn("Gooarchy: 4 → 8", output)
            self.assertIn("package updates completed, but the new Gooarchy tool source was not applied", output)
            self.assertIn("gooarchy source status", output)
        else:
            self.assertIn("AUR package updates failed", output)
        self.assertEqual(self.stages, expected)
        self.assertEqual((self.root / "installed/scottland").read_text(), "scottland 5\n")
        self.assertEqual((self.root / "installed/wayfire").read_text(), "wayfire 6\n")
        self.assertNotIn("Gooarchy update completed.", output)

    def test_failure_after_rebuilt_pair_installed_restores_wayfire_core_and_sunlight(self):
        self.configure_local_desktop(sunlight=True)
        self.write("transaction/wayfire", "wayfire 6")
        output = self.update(code=1, FAIL_AFTER_INSTALL="1")
        saved = self.root / "cache/gooarchy/update-recovery"
        archives = [saved / f"{name}-{version}.pkg.tar.zst" for name, version in
                    (("wayfire", "1"), ("scottland", "2"), ("scottland-sunlight", "2"))]
        self.assertEqual(self.stages, [
            ALL, SUNLIGHT, SOURCE, LOCAL, WAYFIRE, "gooarchy-source edit update --path",
            "rebuild fixture/repo tag v2",
            "pacman -U --noconfirm -- " + " ".join(map(str, archives)),
            QUERY + "wayfire scottland scottland-sunlight",
        ])
        self.assertEqual([(self.root / "installed" / name).read_text().strip()
                          for name in ("wayfire", "scottland", "scottland-sunlight")],
                         ["wayfire 1", "scottland 2", "scottland-sunlight 2"])
        self.assertIn("local Scottland rebuild failed", output)
        self.assertIn("left on the working versions", output)
        self.assertNotIn("Gooarchy update completed.", output)

    def test_source_adoption_pending_after_aur_keeps_rebuilt_pair(self):
        self.changed_local(PENDING="1")

    def test_aur_failure_keeps_rebuilt_pair(self):
        self.changed_local(FAIL_AUR="1")

    def test_declined_prompt_skips_archive_preservation_and_mutation(self):
        self.configure_local_desktop()
        output = self.update(answer="")
        self.assertIn("Continue? [y/N]", output)
        self.assertIn("Update cancelled", output)
        self.assertEqual(self.stages, [ALL])
        self.assertEqual(self.calls[1:], ["df --output=avail --block-size=1 /", ALL])
        self.assertFalse((self.root / "cache").exists())

    def test_contended_lock_stops_before_inhibition(self):
        with (self.root / f"gooarchy-update-{os.getuid()}.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            output = self.update(code=1)
        self.assertIn("another Gooarchy update is already running", output)
        self.assertEqual(self.calls, [])

    def test_inhibitor_failure_propagates_its_status(self):
        self.update(code=34, INHIBIT_EXIT="34")
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0].startswith("systemd-inhibit "))


if __name__ == "__main__":
    unittest.main()
