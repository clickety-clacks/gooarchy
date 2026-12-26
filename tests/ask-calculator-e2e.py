#!/usr/bin/env python3
"""Run after npm ci in ask/bridge. Optionally pass an installed math.js path."""
import difflib
import json
from pathlib import Path
import subprocess
import sys

HELPER = Path(__file__).resolve().parents[1] / "ask/bridge/math.js"
# Expected replies shared by Gooarchy and the Omarchy Ask import in PROVENANCE.md.
CASES = [
    ("files from yesterday", None),
    ("2 + 3 * 4 - 5", ("2 + 3 * 4 - 5", "9")),
    ("3 km to m", ("3 km to m", "3000 m")),
    ("32 F to C", ("32 degF to degC", "0 degC")),
    ("sqrt(81)", ("sqrt(81)", "9")),
    ("mean(2, 4, 9)", ("mean(2, 4, 9)", "5")),
    ("add 1, 2, 3", ("sum(1, 2, 3)", "6")),
    ("2 +", None),
    ("1 / 0", None),
    ("(a = 3) + 2", None),
    ("sqrt([9])", None),
    ("pow(2,10001)", None),
    ("7 * 6", ("7 * 6", "42")),
]


def main(helper):
    requests = []
    expected = []
    for index, (query, result) in enumerate(CASES):
        request = {"id": len(CASES) - index, "query": query}
        requests.append(json.dumps(request))
        value = None if result is None else dict(zip(("expression", "answer"), result))
        expected.append({**request, "result": value})
    run = subprocess.run(["node", helper], input="\n".join(requests) + "\n",
                         text=True, stdout=subprocess.PIPE, check=True, timeout=30)
    actual = [json.loads(line) for line in run.stdout.splitlines()]
    if actual != expected:
        raise SystemExit("\n".join(difflib.unified_diff(
            [repr(row) for row in expected], [repr(row) for row in actual],
            fromfile="expected", tofile="received", lineterm="")))
    print(f"Passed {len(expected)} ordered calculator replies")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HELPER)
