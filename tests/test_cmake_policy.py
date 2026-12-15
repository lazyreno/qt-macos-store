import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CMakePolicyTests(unittest.TestCase):
    def test_optional_pkg_config_lookup_keeps_cmake_commands_available(self):
        cmake = shutil.which("cmake")
        self.assertIsNotNone(cmake, "CMake is required for the configure-policy regression test")
        text = (ROOT / "scripts/environment.sh").read_text()
        block = re.search(r"^qt_store_cmake_args=\(.*?^\)", text, re.M | re.S)
        self.assertIsNotNone(block, "Qt configure arguments were not found")
        with tempfile.TemporaryDirectory(prefix="qt-cmake-policy-") as directory:
            root = Path(directory)
            environment = os.environ.copy()
            environment.update({
                "QT_STORE_WORK": str(root), "QT_STORE_PREFIX": str(root / "sdk"),
                "QT_STORE_PYTHON": "python3", "DEVELOPER_DIR": str(root / "xcode"),
                "CC": "clang", "CXX": "clang++", "SDKROOT": str(root / "sysroot"),
                "MACOSX_DEPLOYMENT_TARGET": "13.0",
            })
            command = block.group() + '\nprintf "%s\\0" "${qt_store_cmake_args[@]}"'
            arguments = subprocess.check_output(["/bin/bash", "-eu", "-c", command], env=environment)
            arguments = arguments.decode().rstrip("\0").split("\0")
            script = root / "check.cmake"
            script.write_text(
                "cmake_minimum_required(VERSION 3.22)\n"
                "find_package(PkgConfig QUIET)\n"
                'pkg_check_modules(QT_ABSENT QUIET "qt-store-package-that-does-not-exist")\n'
                'if(QT_ABSENT_FOUND OR PkgConfig_FOUND)\n'
                '  message(FATAL_ERROR "Unexpected external package or tool")\n'
                'endif()\n'
                'foreach(prefix /usr/local /opt/homebrew)\n'
                '  if(NOT prefix IN_LIST CMAKE_IGNORE_PREFIX_PATH)\n'
                '    message(FATAL_ERROR "Dependency isolation was removed")\n'
                '  endif()\n'
                'endforeach()\n'
            )
            # Force an unavailable tool to exercise the same optional fallback as Qt.
            result = subprocess.run([cmake, *arguments, "-DPKG_CONFIG_EXECUTABLE=/nonexistent/pkg-config",
                                     "-P", str(script)], cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
