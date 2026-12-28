# Instrumented E2E performance

The dedicated [performance workflow](../.github/workflows/performance.yml) runs nightly using Gooarchy and Scottland main. It also runs on demand with an optional Scottland branch, tag or SHA. It builds from the tested source, uses a disposable Arch environment on a hosted Linux VM, and records measurements without pass thresholds. The Scottland checkout is a separate measurement target. Gooarchy installs continue to use the distro's release pins.

```sh
gh workflow run performance.yml -R clickety-clacks/gooarchy --ref main
gh workflow run performance.yml -R clickety-clacks/gooarchy --ref main \
  -f scottland_ref=main -f baseline_run_id=123456789
```

Use the numeric run ID from an earlier performance run in the same repository for `baseline_run_id`. Compare runs with the same fixture and comparable execution environments. Headless Wayfire timing describes the compositor in the fixture. Physical scan-out, input devices, drivers and displays have their own timing.

The Scottland suite starts three isolated Wayfire sessions with Pixman and
Cairo-rendered GTK clients. It measures time to Scottland IPC and the first
output buffer commit, Alt to active window-mode hints, hint hold to settled
pair scaling, and Backslash to Gather solver and layout completion. It records
compositor RSS and high-water RSS plus the intervals between successful
output buffer commits during scaling and Gather.

The Gooarchy suite measures web-app launcher installation and removal through
the production CLI. It records 30 install/remove pairs against disposable XDG
data seeded with 16 managed launchers and 128 ordinary launchers. Each sample
includes CLI startup and exit. Build, seeding and file checks happen outside
the measured interval. The workflow fetches locked Rust dependencies before
running the fixture offline. Ask's provider-backed response time is outside
this fixture.

The workflow publishes:

- `performance-observations` with each suite's samples, raw evidence, adapter log and `result.json`.
- `performance-report` with `report.json` and `summary.md`, including sample counts, percentiles, tested revisions and changes against a supplied baseline. The summary also appears on the workflow run page.

The [Ops runner contract](https://github.com/clickety-clacks/harklight-e2e/blob/0e9ada627e36ae61f87f1078c03b28596ab17a6b/perf/README.md) describes the report and measurement format.
