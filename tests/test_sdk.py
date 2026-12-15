import importlib.util
import io
import tarfile
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ConfigurationTests(unittest.TestCase):
    def test_configuration_is_valid(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/sdk.py"), "check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class SDKTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("sdk", ROOT / "scripts/sdk.py")
        cls.sdk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sdk)

    def test_corrupt_download_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.tar.xz"
            path.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.sdk.verify_digest(path, "0" * 64)

    def test_download_retries_transient_server_failure(self):
        error = urllib.error.HTTPError("https://example.com/source", 503, "unavailable", {}, None)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "source.part"
            with patch.object(self.sdk.urllib.request, "urlopen", side_effect=[error, io.BytesIO(b"source")]) as request:
                with patch.object(self.sdk.time, "sleep"):
                    self.sdk.download("https://example.com/source", output)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(output.read_bytes(), b"source")

    def test_download_does_not_retry_missing_source(self):
        error = urllib.error.HTTPError("https://example.com/source", 404, "missing", {}, None)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.sdk.urllib.request, "urlopen", side_effect=error) as request:
                with self.assertRaises(urllib.error.HTTPError):
                    self.sdk.download("https://example.com/source", Path(directory) / "source.part")
            self.assertEqual(request.call_count, 1)

    def test_ffmpeg_disabled_required_capability_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            values = {name: 1 for name in self.sdk.FFMPEG_REQUIRED_FEATURES}
            (root / "config.h").write_text("\n".join(f"#define {n} {v}" for n, v in values.items()))
            (root / "config_components.h").write_text("")
            self.sdk.check_ffmpeg(root)
            for name in ("HAVE_PTHREADS", "CONFIG_ZLIB", "CONFIG_H264_VIDEOTOOLBOX_HWACCEL"):
                values[name] = 0
                (root / "config.h").write_text("\n".join(f"#define {n} {v}" for n, v in values.items()))
                with self.assertRaisesRegex(ValueError, name):
                    self.sdk.check_ffmpeg(root)
                values[name] = 1

    def test_archive_preserves_symlinks_and_executable_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "macos-store"
            (root / "bin").mkdir(parents=True)
            (root / "bin/tool").write_bytes(b"fixture")
            (root / "bin/tool").chmod(0o755)
            (root / "bin/tool-alias").symlink_to("tool")
            archive = root.parent / "sdk.tar.gz"
            with tarfile.open(archive, "w:gz") as package:
                package.add(root, arcname=root.name)
            self.sdk.validate_archive(archive, root)

            def remove_permission(info):
                if info.name.endswith("/tool"):
                    info.mode = 0o644
                return info

            with tarfile.open(archive, "w:gz") as package:
                package.add(root, arcname=root.name, filter=remove_permission)
            with self.assertRaisesRegex(ValueError, "permissions"):
                self.sdk.validate_archive(archive, root)

    def test_archive_missing_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "macos-store"
            root.mkdir()
            (root / "manifest.json").write_text("{}")
            archive = root.parent / "sdk.tar.gz"
            with tarfile.open(archive, "w:gz") as package:
                package.add(root, arcname=root.name, recursive=False)
            with self.assertRaisesRegex(ValueError, "contents"):
                self.sdk.validate_archive(archive, root)

    def test_architecture_specific_header_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for arch in ("x86_64", "arm64"):
                (root / arch).mkdir()
                (root / arch / "config.h").write_text(f"#define CPU_{arch} 1\n")
            self.sdk.merge_headers(root / "x86_64", root / "arm64", root / "out")
            text = (root / "out/config.h").read_text()
            self.assertIn("__aarch64__", text)
            self.assertIn("__x86_64__", text)
            for arch in ("x86_64", "arm64"):
                self.assertIn(f"CPU_{arch}", (root / f"out/{arch}/config.h").read_text())

    def test_missing_header_in_one_architecture_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "x86_64").mkdir()
            (root / "arm64").mkdir()
            (root / "x86_64/config.h").write_text("int x;")
            with self.assertRaisesRegex(ValueError, "header sets"):
                self.sdk.merge_headers(root / "x86_64", root / "arm64", root / "out")

    def test_system_and_bundled_dependencies_are_allowed(self):
        for path in ("/usr/lib/libSystem.B.dylib", "/System/Library/Frameworks/AppKit.framework/AppKit",
                     "@rpath/QtCore.framework/Versions/A/QtCore", "@loader_path/libavutil.59.dylib"):
            self.assertTrue(self.sdk.allowed_dependency(path), path)

    def test_build_machine_and_private_framework_dependencies_are_rejected(self):
        for path in ("/opt/homebrew/lib/libssl.dylib", "/usr/local/lib/libcrypto.dylib",
                     "/Users/runner/work/deps/lib/libavcodec.dylib",
                     "/System/Library/PrivateFrameworks/Foo.framework/Foo"):
            self.assertFalse(self.sdk.allowed_dependency(path), path)

    def test_private_api_scan_uses_imports_and_selector_references(self):
        self.sdk.check_private_apis("U _malloc", "normalCursor")
        for name in ("___ulock_wait2", "___ulock_wake", "_csr_get_active_config"):
            with self.assertRaisesRegex(ValueError, "private API"):
                self.sdk.check_private_apis(f"U {name}", "")
        with self.assertRaisesRegex(ValueError, "private API"):
            self.sdk.check_private_apis("", "busyButClickableCursor")

    def test_higher_minimum_system_version_is_rejected(self):
        self.sdk.check_minos("cmd LC_BUILD_VERSION\nminos 13.0\nversion 1700.0", "13.0")
        with self.assertRaisesRegex(ValueError, "minimum macOS"):
            self.sdk.check_minos("cmd LC_BUILD_VERSION\nminos 14.0", "13.0")

    def test_legacy_minimum_version_command_is_checked(self):
        with self.assertRaisesRegex(ValueError, "minimum macOS"):
            self.sdk.check_minos("cmd LC_VERSION_MIN_MACOSX\nversion 14.0", "13.0")

    def test_missing_minimum_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "minimum macOS"):
            self.sdk.check_minos("cmd LC_UUID\nuuid ABCDEF", "13.0")

    def test_selector_scan_does_not_match_unreferenced_strings(self):
        metadata = ("Contents of (__TEXT,__cstring) section\n0x1 _helpCursor\n"
                    "Contents of (__DATA_CONST,__objc_selrefs) section\n0x2 arrowCursor\n"
                    "Contents of (__DATA,__other) section\n0x3 busyButClickableCursor\n")
        self.assertEqual(self.sdk.selector_references(metadata), "0x2 arrowCursor")


if __name__ == "__main__":
    unittest.main()
