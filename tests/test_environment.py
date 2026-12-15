import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class EnvironmentTests(unittest.TestCase):
    def xcode_version(self, producer):
        text = (ROOT / "scripts/environment.sh").read_text()
        block = re.search(r"^actual_xcode=.*?(?=^actual_sdk=)", text, re.M | re.S)
        self.assertIsNotNone(block, "Xcode version lookup was not found")
        with tempfile.TemporaryDirectory(prefix="qt-xcode-version-") as directory:
            root = Path(directory)
            command = root / "xcodebuild"
            command.write_text("#!/usr/bin/env python3\nimport sys\n" + producer)
            command.chmod(0o755)
            environment = os.environ.copy()
            environment["PATH"] = str(root) + os.pathsep + environment["PATH"]
            script = "set -euo pipefail\n" + block.group() + '\nprintf "%s\\n" "$actual_xcode"'
            return subprocess.run(["/bin/bash", "-c", script], env=environment,
                                  capture_output=True, text=True)

    def test_xcode_version_reads_all_output_before_selecting_first_line(self):
        # More than a pipe buffer forces an early-closing reader to break the producer.
        result = self.xcode_version(
            "print('Xcode 26.0.1', flush=True)\n"
            "sys.stdout.write('Build version fixture\\n' * 131072)\n"
            "sys.stdout.flush()\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "Xcode 26.0.1")

    def test_xcode_version_does_not_hide_tool_failure(self):
        result = self.xcode_version(
            "print('Xcode 26.0.1')\n"
            "sys.exit(23)\n"
        )
        self.assertEqual(result.returncode, 23, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
