"""Exercise the Ask panel's JSON-lines search bridge with isolated search roots."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest


BRIDGE = Path(os.environ.get("ASK_TEST_BRIDGE", Path(__file__).resolve().parents[1]
                             / "ask/bridge/files.js")).resolve()


class FileSearchJourney(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / "search"
        self.root.mkdir()
        self.bin = self.scratch / "bin"
        self.bin.mkdir()

    def command(self, name, script):
        path = self.bin / name
        path.write_text(script)
        path.chmod(0o755)

    async def start(self, bridge=BRIDGE, index=False):
        self.proc = await asyncio.create_subprocess_exec(
            "node", bridge, env={
                **os.environ, "HOME": str(self.root), "ASK_FILE_ROOT": str(self.root),
                "ASK_FILE_SETTINGS": str(self.scratch / "settings.json"),
                "ASK_DISABLE_FILE_INDEX": "0" if index else "1", "ASK_REPO_SEARCH_DEPTH": "4",
                "PATH": os.pathsep.join([str(self.bin), os.environ["PATH"]]),
            }, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=1024 * 1024,
        )
        self.addAsyncCleanup(self.close)

    async def close(self):
        self.proc.stdin.close()
        try:
            await asyncio.wait_for(self.proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            self.proc.kill()
            await self.proc.wait()
            raise
        self.assertEqual(self.proc.returncode, 0)

    async def event(self):
        line = await self.proc.stdout.readline()
        self.assertTrue(line, "Bridge exited before the expected search result")
        return json.loads(line)

    async def query(self, query, focused=False):
        # The panel can reuse an id. The new query must replace the old generation.
        self.query_text = query
        message = {"id": 1, "query": query, "focused": focused}
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        await self.proc.stdin.drain()

        async def initial():
            while True:
                event = await self.event()
                if event["query"] == query:
                    self.assertEqual((event["id"], event["rows"], event["repos"]), (1, [], []))
                    return event

        return await asyncio.wait_for(initial(), 10)

    async def until(self, predicate):
        async def read():
            while True:
                event = await self.event()
                self.assertEqual((event["id"], event["query"]), (1, self.query_text))
                if predicate(event):
                    return event

        return await asyncio.wait_for(read(), 30)

    async def completed(self):
        return await self.until(lambda e: e["complete"] and e["repoComplete"])

    async def test_files_and_repositories_overflow(self):
        newest = []
        older = []
        repos = []
        for i in reversed(range(220)):
            name = f"match-{i:03}"
            (self.root / name / ".git").mkdir(parents=True)
            repos.append(name)
            filename = f"{name}.txt"
            path = self.root / filename
            path.touch()
            # Newer files interleave with older ones in lexical order.
            seconds = 1700000000 + (i % 3 == 2)
            os.utime(path, (seconds, seconds))
            group = newest if i % 3 == 2 else older
            group.append((filename, seconds * 1000))

        await self.start()
        await self.query("match")
        result = await self.completed()
        self.assertEqual(result["totalMatched"], 180)
        self.assertEqual(result["repoTotalMatched"], 180)
        self.assertIs(result["capped"], True)
        self.assertIs(result["repoCapped"], True)
        self.assertEqual(
            [(row["relativePath"], row["modifiedMs"]) for row in result["rows"]],
            (sorted(newest) + sorted(older))[:100],
        )
        self.assertEqual([row["relativePath"] for row in result["repos"]], sorted(repos)[:100])

        for query, files, projects in [
            ("match-219", ["match-219.txt"], ["match-219"]),
            ("absent", [], []),
        ]:
            await self.query(query)
            result = await self.completed()
            self.assertEqual([r["relativePath"] for r in result["rows"]], files)
            self.assertEqual([r["relativePath"] for r in result["repos"]], projects)
            self.assertEqual((result["totalMatched"], result["repoTotalMatched"]),
                             (len(files), len(projects)))
            self.assertFalse(result["capped"] or result["repoCapped"])

    async def test_partial_scan_then_supersede_stalled_scan(self):
        for name in ["old-visible", "piece-visible", "piece-tail", "fresh"]:
            (self.root / name).touch()
        fd = shutil.which("fd")
        self.assertIsNotNone(fd, "fd must be on PATH")
        (self.bin / "real-fd").symlink_to(fd)
        self.command("fd", r"""#!/bin/sh
for arg do
    if [ "$arg" = --full-path ]; then
        case "$(cat "$ASK_FILE_ROOT/../scan-mode")" in
            partial) printf '%s\0%s' "$ASK_FILE_ROOT/piece-visible" "$ASK_FILE_ROOT/piece-tail"; exit 0 ;;
            stalled) printf '%s\0' "$ASK_FILE_ROOT/old-visible"; exec sleep 60 ;;
        esac
    fi
done
exec real-fd "$@"
""")
        mode = self.scratch / "scan-mode"
        mode.write_text("partial")
        await self.start()
        await self.query("piece")
        result = await self.until(lambda e: e["repoComplete"] and e["rows"])
        self.assertEqual([r["relativePath"] for r in result["rows"]], ["piece-visible"])
        self.assertFalse(result["complete"])

        mode.write_text("stalled")
        await self.query("old")
        event = await self.until(lambda e: e["rows"])
        self.assertEqual([r["relativePath"] for r in event["rows"]], ["old-visible"])
        self.assertFalse(event["complete"])

        mode.write_text("live")
        await self.query("fresh")
        result = await self.until(lambda e: e["complete"] and e["repoComplete"] and e["rows"])
        self.assertEqual([r["relativePath"] for r in result["rows"]], ["fresh"])

    async def test_focused_search_combines_live_and_index_results(self):
        # Keep the shipped workers and control only their external data sources.
        # Repeated fuzzy candidates with revised scores make cached ordering observable.
        bridge = self.scratch / "bridge"
        shutil.copytree(BRIDGE.parent, bridge, ignore=shutil.ignore_patterns("node_modules"))
        package = bridge / "node_modules/@ff-labs/fff-node"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"type":"module","main":"index.js"}')
        (package / "index.js").write_text("""
export const FileFinder = { create: () => ({ ok: true, value: {
    waitForScan: () => ({ ok: true, value: true }),
    fileSearch: () => ({ ok: true, value: {
        items: ["a-x-b-c", "b-a-b-c", "a-x-b-c"].map(relativePath => ({ relativePath })),
        scores: [10, 20, 30].map(total => ({ total, baseScore: 20, filenameBonus: 5 })),
        totalMatched: 3
    } }),
    destroy() {}
} }) };
""")
        (self.root / "indexed").mkdir()
        (self.root / ".fdignore").write_text("indexed/\n")
        for name in ["abc", "a-x-b-c", "b-a-b-c", "indexed/abc-found", "indexed/abc-fragment"]:
            path = self.root / name
            path.touch()
            os.utime(path, (1700000000, 1700000000))
        self.command("plocate", r"""#!/bin/sh
printf '%s\0%s' "$ASK_FILE_ROOT/indexed/abc-found" "$ASK_FILE_ROOT/indexed/abc-fragment"
""")
        await self.start(bridge / BRIDGE.name, index=True)
        await self.query("abc", focused=True)
        result = await self.until(lambda e: e["complete"] and e["repoComplete"]
                                  and any(r["relativePath"] == "indexed/abc-found" for r in e["rows"]))
        self.assertEqual([r["relativePath"] for r in result["rows"]],
                         ["abc", "indexed/abc-found", "b-a-b-c", "a-x-b-c"])
        self.assertEqual(result["totalMatched"], 4)
        self.assertFalse(result["capped"])

    async def test_focused_search_without_optional_dependency(self):
        bridge = self.scratch / "bridge"
        shutil.copytree(BRIDGE.parent, bridge, ignore=shutil.ignore_patterns("node_modules"))
        (self.root / "literal.txt").touch()
        await self.start(bridge / BRIDGE.name, index=True)
        await self.query("literal", focused=True)
        result = await self.until(lambda e: e["repoComplete"] and e["rows"])
        self.assertEqual([r["relativePath"] for r in result["rows"]], ["literal.txt"])
        self.assertFalse(result["complete"])
        await self.query("literal.txt")
        self.assertTrue((await self.completed())["complete"])


if __name__ == "__main__":
    unittest.main()
