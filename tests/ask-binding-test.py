"""Exercise the packaged config hook with Scottland's base/override inputs."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

GENERATOR = Path(__file__).resolve().parents[1] / "session/45-gooarchy-ask"
DEFAULT = "[command]\nbinding_gooarchy_ask = <super> KEY_SPACE\ncommand_gooarchy_ask = gooarchy-ask\n"
ASK_COMMAND = "[command]\ncommand_gooarchy_ask = gooarchy-ask\n"


class AskBindingTest(unittest.TestCase):
    def generate(self, base="", overrides="", adapter=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "scottland").mkdir()
            (root / "scottland/overrides.ini").write_text(overrides)
            (root / "base.ini").write_text(base)
            hooks = root / "hooks"
            if adapter:
                importer = hooks / "config.d/50-omarchy-shortcuts"
                importer.parent.mkdir(parents=True)
                importer.touch(mode=0o755)
            return subprocess.check_output(
                [GENERATOR, root / "base.ini"],
                env={**os.environ, "SCOTTLAND_HOOKS": str(hooks), "XDG_CONFIG_HOME": temp},
                text=True,
            )

    def test_default_and_adapter(self):
        self.assertEqual(self.generate(), DEFAULT)
        self.assertEqual(self.generate(adapter=True), "")

    def test_explicit_ask_binding(self):
        for value in ("none", "<super> KEY_A", "<super> KEY_SPACE"):
            for file in ("base", "overrides"):
                with self.subTest(value=value, file=file):
                    self.assertEqual(
                        self.generate(**{file: f"[command]\nbinding_gooarchy_ask = {value}\n"}),
                        ASK_COMMAND,
                    )
        self.assertEqual(self.generate(
            "[command]\nrepeatable_binding_gooarchy_ask = <super> KEY_A\ncommand_gooarchy_ask = custom\n"
        ), "")

    def test_existing_owners_and_override_precedence(self):
        other = "[command]\nbinding_custom = <shift> KEY_F | <super> KEY_SPACE\ncommand_custom = foot\n"
        self.assertEqual(self.generate(base=other), "")
        self.assertEqual(self.generate(overrides=other), "")
        self.assertEqual(self.generate(base=other, overrides="[command]\nbinding_custom = none\n"),
                         DEFAULT)
        self.assertEqual(self.generate(overrides="[scottland]\nremap_from_launcher = Super+space\n"), "")


if __name__ == "__main__":
    unittest.main()
