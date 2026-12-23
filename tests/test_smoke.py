import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "sys_snapshot.py"


class SmokeTest(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True, text=True, timeout=60,
        )

    def test_help(self):
        result = self.run_tool("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage", (result.stdout + result.stderr).lower())

    def test_version(self):
        result = self.run_tool("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2.0.0", result.stdout + result.stderr)

    def test_text_run(self):
        result = self.run_tool()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sys_snapshot", result.stdout)

    def test_json_shape(self):
        result = self.run_tool("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        snap = json.loads(result.stdout)
        self.assertEqual(snap["version"], "2.0.0")
        self.assertIn("timestamp", snap)
        self.assertIn("system", snap)
        self.assertIn("cpu", snap)
        self.assertIn("model", snap["cpu"])
        self.assertIn("disks", snap)
        self.assertIn("network", snap)
        self.assertIn("gpu", snap)

    def test_only_filter(self):
        result = self.run_tool("--json", "--only", "cpu")
        self.assertEqual(result.returncode, 0, result.stderr)
        snap = json.loads(result.stdout)
        self.assertIn("cpu", snap)
        self.assertNotIn("disks", snap)
        self.assertNotIn("system", snap)

    def test_only_bad_section(self):
        result = self.run_tool("--only", "bogus")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown section", result.stderr)

    def test_top_limit(self):
        result = self.run_tool("--json", "--top", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        snap = json.loads(result.stdout)
        self.assertLessEqual(len(snap["top_processes"]), 2)

    def test_save(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "snap.json"
            result = self.run_tool("--json", "--save", str(target))
            self.assertEqual(result.returncode, 0, result.stderr)
            saved = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(saved["tool"], "sys_snapshot")

    def test_compare_detects_reboot(self):
        old = {
            "timestamp": "2000-01-01T00:00:00+00:00",
            "system": {"boot_time": "2000-01-01T00:00:00"},
            "cpu": {"percent": 1.0},
            "memory": {"ram": {"pct": 10.0}},
            "disks": [],
            "top_processes": [],
        }
        with tempfile.TemporaryDirectory() as td:
            old_file = Path(td) / "old.json"
            old_file.write_text(json.dumps(old), encoding="utf-8")
            result = self.run_tool("--compare", str(old_file))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("REBOOTED", result.stdout)

    def test_compare_missing_file(self):
        result = self.run_tool("--compare", "/nonexistent/old.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read compare file", result.stderr)


if __name__ == "__main__":
    unittest.main()
