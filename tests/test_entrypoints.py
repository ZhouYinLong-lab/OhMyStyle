from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class EntrypointTests(unittest.TestCase):
    def test_cli_help_entrypoints_start(self) -> None:
        for name in ("ohmystyle.py", "ohmystyle_http.py", "ohmystyle_mcp.py"):
            with self.subTest(name=name):
                completed = subprocess.run(
                    [sys.executable, str(ROOT / "tools" / name), "--help"],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn("usage:", completed.stdout.lower())


if __name__ == "__main__":
    unittest.main()
