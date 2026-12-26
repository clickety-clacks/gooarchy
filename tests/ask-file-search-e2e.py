"""Exercise the Ask panel's JSON-lines search bridge with real fd scans."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest


BRIDGE = Path(__file__).resolve().parents[1] / "ask/bridge/files.js"


class FileSearchJourney(unittest.IsolatedAsyncioTestCase):
    async def test_files_and_repositories_overflow(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            newest = []
            older = []
            repos = []
            for i in reversed(range(220)):
                name = f"match-{i:03}"
                directory = root / name
                directory.mkdir()
                (directory / ".git").mkdir()
                repos.append(name)
                filename = f"match-{i:03}.txt"
                path = root / filename
                path.touch()
                # Newer files interleave with older ones in lexical order.
                seconds = 1700000000 + (i % 3 == 2)
                os.utime(path, (seconds, seconds))
                group = newest if i % 3 == 2 else older
                group.append((filename, seconds * 1000))

            proc = await asyncio.create_subprocess_exec(
                "node", os.environ.get("ASK_TEST_BRIDGE", BRIDGE),
                env={**os.environ, "HOME": scratch, "ASK_FILE_ROOT": scratch,
                     "ASK_FILE_SETTINGS": str(root / "settings.json"),
                     "ASK_DISABLE_FILE_INDEX": "1", "ASK_REPO_SEARCH_DEPTH": "4"},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                limit=1024 * 1024,
            )
            try:
                proc.stdin.write(b'{"id":1,"query":"match"}\n')

                async def completed():
                    while line := await proc.stdout.readline():
                        event = json.loads(line)
                        self.assertEqual((event["id"], event["query"]), (1, "match"))
                        if event["complete"] and event["repoComplete"]:
                            return event
                    self.fail("Bridge closed before both searches completed")

                result = await asyncio.wait_for(completed(), timeout=30)
                self.assertEqual(result["totalMatched"], 180)
                self.assertEqual(result["repoTotalMatched"], 180)
                self.assertIs(result["capped"], True)
                self.assertIs(result["repoCapped"], True)
                self.assertEqual(
                    [(row["relativePath"], row["modifiedMs"]) for row in result["rows"]],
                    (sorted(newest) + sorted(older))[:100],
                )
                self.assertEqual([row["relativePath"] for row in result["repos"]],
                                 sorted(repos)[:100])
            finally:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    raise
            self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
