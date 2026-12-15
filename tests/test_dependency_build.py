import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DependencyBuildTests(unittest.TestCase):
    def test_nasm_initializes_object_directories_before_build(self):
        # NASM 2.16.03's all target runs dirs first; the nasm target does not.
        # A tiny Makefile exercises that contract without compiling a compiler or SDK.
        with tempfile.TemporaryDirectory(prefix="nasm-build-") as directory:
            root = Path(directory)
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copy2(ROOT / "scripts/build-dependencies.sh", scripts)
            work = root / "work"
            (work / "tools/bin").mkdir(parents=True)
            (work / "logs").mkdir()
            source = work / "sources/nasm"
            source.mkdir(parents=True)
            (source / "configure").write_text(
                "#!/bin/sh\ncat > Makefile <<'EOF'\n"
                "all: dirs\n\t$(MAKE) nasm\n"
                "dirs:\n\tmkdir -p asm stdlib\n"
                "nasm:\n\ttest -d asm && test -d stdlib\n"
                "\tprintf '#!/bin/sh\\necho NASM-fixture\\n' > nasm\n"
                "\tchmod +x nasm\nEOF\n"
            )
            (source / "configure").chmod(0o755)
            # Stop at the next source fetch: this test only exercises the NASM stage.
            (scripts / "sdk.py").write_text(
                "import sys\nsys.exit(0 if sys.argv[-1] == 'nasm' else 99)\n"
            )
            values = {
                "QT_STORE_ROOT": str(root), "QT_STORE_WORK": str(work),
                "QT_STORE_PYTHON": sys.executable, "QT_STORE_JOBS": "2",
            }
            (scripts / "environment.sh").write_text(
                "set -euo pipefail\n" + "\n".join(f"{key}={shlex.quote(value)}" for key, value in values.items()) + "\n"
            )
            result = subprocess.run(["/bin/bash", str(scripts / "build-dependencies.sh")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 99, result.stdout + result.stderr)
            nasm = work / "tools/bin/nasm"
            self.assertTrue(nasm.is_file())
            self.assertEqual(subprocess.check_output([str(nasm)], text=True).strip(), "NASM-fixture")


if __name__ == "__main__":
    unittest.main()
