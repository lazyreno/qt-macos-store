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

    def framework_header(self, root, value=1):
        framework = root / "lib/QtCore.framework"
        headers = framework / "Versions/A/Headers"
        headers.mkdir(parents=True)
        (framework / "Versions/Current").symlink_to("A", target_is_directory=True)
        (framework / "Headers").symlink_to("Versions/Current/Headers", target_is_directory=True)
        header = headers / "qconfig.h"
        header.write_text(f"#define QT_FEATURE_appstore_compliant {value}\n")
        return header

    def test_final_audit_reads_framework_configuration_header(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.framework_header(root)
            for component in ("Core", "Gui", "Network", "Sql", "Concurrent", "Test", "Qml", "Quick",
                              "QuickControls2", "OpenGL", "Svg", "Multimedia", "LinguistTools"):
                config = root / f"lib/cmake/Qt6{component}/Qt6{component}Config.cmake"
                config.parent.mkdir(parents=True)
                config.write_text("# SDK fixture\n")
            for name in ("platforms/libqcocoa.dylib", "multimedia/libffmpegmediaplugin.dylib",
                         "multimedia/libdarwinmediaplugin.dylib", "sqldrivers/libqsqlite.dylib",
                         "tls/libqopensslbackend.dylib", "tls/libqsecuretransportbackend.dylib"):
                plugin = root / "plugins" / name
                plugin.parent.mkdir(parents=True, exist_ok=True)
                plugin.write_bytes(b"fixture")
            for name in self.sdk.SOURCES:
                license_file = root / "licenses" / name / "LICENSE"
                license_file.parent.mkdir(parents=True)
                license_file.write_text("Fixture license\n")
            with patch.object(self.sdk, "audit_binaries") as binary_audit:
                self.sdk.audit(root)
            binary_audit.assert_called_once_with(root)

    def test_disabled_framework_feature_is_rejected_during_binary_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.framework_header(root, -1)
            # An unrelated non-Framework header must not override the actual QtCore header.
            legacy_header = root / "include/QtCore/qconfig.h"
            legacy_header.parent.mkdir(parents=True)
            legacy_header.write_text("#define QT_FEATURE_appstore_compliant 1\n")
            with patch.object(self.sdk, "macho_files", return_value=[]) as files:
                with self.assertRaisesRegex(ValueError, "appstore-compliant is not enabled"):
                    self.sdk.audit_binaries(root)
            files.assert_not_called()

    def test_missing_framework_header_is_rejected_before_binary_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "lib/QtCore.framework").mkdir(parents=True)
            with patch.object(self.sdk, "macho_files", return_value=[]) as files:
                with self.assertRaisesRegex(ValueError, "Missing.*qconfig.h"):
                    self.sdk.audit_binaries(root)
            files.assert_not_called()

    def test_corrupt_download_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.tar.xz"
            path.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.sdk.verify_digest(path, "0" * 64)

    def test_normalize_preserves_relocatable_objects(self):
        for name in ("resource.o", "resource-without-extension"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / name
                content = b"\xca\xfe\xba\xbeobject-fixture"
                path.write_bytes(content)
                path.chmod(0o444)

                def native_tool(*args):
                    if args[:2] == ("otool", "-hv"):
                        return ("MH_MAGIC_64 X86_64 ALL 0x00 OBJECT 4 400 SUBSECTIONS_VIA_SYMBOLS\n"
                                "MH_MAGIC_64 ARM64 ALL 0x00 OBJECT 4 400 SUBSECTIONS_VIA_SYMBOLS\n")
                    if args[:2] in (("otool", "-L"), ("otool", "-l")):
                        return ""
                    self.fail(f"A relocatable object must not be mutated: {args}")

                with patch.object(self.sdk, "run", side_effect=native_tool):
                    self.sdk.normalize(root)
                self.assertEqual(path.read_bytes(), content)
                self.assertEqual(path.stat().st_mode & 0o777, 0o444)

    def test_normalize_still_processes_runtime_macho_types(self):
        for kind in ("EXECUTE", "DYLIB", "BUNDLE"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                # The header type decides processing, not the filename extension.
                path = root / "runtime.o"
                path.write_bytes(b"\xca\xfe\xba\xberuntime-fixture")
                calls = []

                def native_tool(*args):
                    calls.append(args)
                    if args[:2] == ("otool", "-hv"):
                        return f"MH_MAGIC_64 X86_64 ALL 0x00 {kind} 4 400 NOUNDEFS\n"
                    return ""

                with patch.object(self.sdk, "run", side_effect=native_tool):
                    self.sdk.normalize(root)
                self.assertTrue(any(c[:2] == ("install_name_tool", "-add_rpath") for c in calls))
                self.assertTrue(any(c[0] == "codesign" for c in calls))
                self.assertEqual(any(c[:2] == ("install_name_tool", "-id") for c in calls), kind == "DYLIB")

    def test_normalize_rewrites_distinct_dependencies_in_both_slices(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "external/lib/libavcodec.dylib"
            library.parent.mkdir(parents=True)
            library.write_bytes(b"\xca\xfe\xba\xbemacho-fixture")
            (library.parent / "libswresample.dylib").write_bytes(b"dependency")
            references = {"x86_64": "/build/ffmpeg/x86_64/libswresample.dylib",
                          "arm64": "/build/ffmpeg/arm64/libswresample.dylib"}

            def native_tool(*args):
                if args[0] == "otool" and "-hv" in args:
                    return "MH_MAGIC_64 X86_64 ALL 0x00 DYLIB 4 400 NOUNDEFS\n"
                if args[0] == "otool" and "-L" in args:
                    arch = args[args.index("-arch") + 1] if "-arch" in args else "x86_64"
                    arches = ("x86_64", "arm64") if arch == "all" else (arch,)
                    return "".join(f"\t{references[a]} (compatibility version 1.0.0)\n" for a in arches)
                if args[:2] == ("install_name_tool", "-change"):
                    for arch, reference in references.items():
                        if reference == args[2]:
                            references[arch] = args[3]
                return ""

            with patch.object(self.sdk, "run", side_effect=native_tool):
                self.sdk.normalize(root)
            self.assertEqual(references, {"x86_64": "@rpath/libswresample.dylib",
                                          "arm64": "@rpath/libswresample.dylib"})

    def test_dependency_audit_rejects_bad_reference_in_either_slice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "lib").mkdir()
            (root / "lib/libavcodec.dylib").write_bytes(b"\xca\xfe\xba\xbemacho-fixture")
            (root / "lib/libswresample.dylib").write_bytes(b"dependency")
            references = {"x86_64": "@rpath/libswresample.dylib",
                          "arm64": "@rpath/libswresample.dylib"}

            def native_tool(*args):
                if args[:2] == ("lipo", "-archs"):
                    return "x86_64 arm64"
                if args[0] == "otool" and "-l" in args:
                    return "cmd LC_BUILD_VERSION\nminos 13.0\n"
                if args[0] == "otool" and "-L" in args:
                    arch = args[args.index("-arch") + 1] if "-arch" in args else "x86_64"
                    arches = ("x86_64", "arm64") if arch == "all" else (arch,)
                    return "".join(f"\t{references[a]} (compatibility version 1.0.0)\n" for a in arches)
                return ""

            with patch.object(self.sdk, "run", side_effect=native_tool):
                for arch in ("x86_64", "arm64"):
                    for reference in (f"/build/ffmpeg/{arch}/libswresample.dylib",
                                      "@rpath/missing.dylib", "@loader_path/missing.dylib"):
                        with self.subTest(arch=arch, reference=reference):
                            references[arch] = reference
                            with self.assertRaisesRegex(ValueError, f"dependency.*{arch}"):
                                self.sdk.audit_binaries(root)
                            references[arch] = "@rpath/libswresample.dylib"
                self.sdk.audit_binaries(root)
            self.assertTrue((root / "metadata/binary-audit.json").is_file())

    def test_object_imports_remain_subject_to_private_api_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "resource.o").write_bytes(b"\xca\xfe\xba\xbeobject-fixture")

            def native_tool(*args):
                if args[:2] == ("lipo", "-archs"):
                    return "x86_64 arm64"
                if args[0] == "otool" and "-l" in args:
                    return "cmd LC_BUILD_VERSION\nminos 13.0\n"
                if args[0] == "nm":
                    return "U _csr_get_active_config"
                return ""

            with patch.object(self.sdk, "run", side_effect=native_tool):
                with self.assertRaisesRegex(ValueError, "private API"):
                    self.sdk.audit_binaries(root)

    def test_native_tool_failure_retains_original_diagnostics(self):
        errors = io.StringIO()
        with patch("sys.stderr", errors):
            with self.assertRaises(subprocess.CalledProcessError):
                self.sdk.run(sys.executable, "-c",
                             "import sys; sys.stderr.buffer.write(b'native tool detail \\x89\\n'); sys.exit(1)")
        self.assertIn("native tool detail", errors.getvalue())
        self.assertIn("\\x89", errors.getvalue())

    def test_non_utf8_native_output_preserves_private_selector_detection(self):
        output = self.sdk.run(sys.executable, "-c",
                              "import sys; sys.stdout.buffer.write(b'\\x89\\xff\\n"
                              "Contents of (__DATA,__objc_selrefs) section\\n0x1 _helpCursor\\n')")
        self.assertIn("\\x89\\xff", output)
        with self.assertRaisesRegex(ValueError, "private API"):
            self.sdk.check_private_apis("", self.sdk.selector_references(output))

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
