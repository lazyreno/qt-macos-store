#!/usr/bin/env python3
"""Source locking, universal dependency merge, and SDK delivery checks."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
SDK = WORK / "sdk/macos-store"
CONFIG = json.loads((ROOT / "config/build.json").read_text())
SOURCES = json.loads((ROOT / "config/source-lock.json").read_text())
OFFICIAL = json.loads((ROOT / "config/official-macos.json").read_text())
PRIVATE_SYMBOLS = {"___ulock_wait2", "___ulock_wake", "_csr_get_active_config"}
PRIVATE_SELECTORS = {
    "_helpCursor", "busyButClickableCursor", "_windowResizeNorthSouthCursor",
    "_windowResizeEastWestCursor", "_windowResizeNorthEastSouthWestCursor",
    "_windowResizeNorthWestSouthEastCursor",
}
FFMPEG_REQUIRED_FEATURES = (
    "HAVE_PTHREADS", "CONFIG_ZLIB", "CONFIG_ICONV", "CONFIG_SECURETRANSPORT",
    "CONFIG_TLS_PROTOCOL", "CONFIG_BZLIB",
    "CONFIG_VIDEOTOOLBOX", "CONFIG_AUDIOTOOLBOX", "CONFIG_AVCODEC", "CONFIG_AVFORMAT",
    "CONFIG_AVUTIL", "CONFIG_SWRESAMPLE", "CONFIG_SWSCALE", "CONFIG_H264_DECODER",
    "CONFIG_HEVC_DECODER", "CONFIG_AAC_DECODER", "CONFIG_PNG_DECODER",
    "CONFIG_H264_VIDEOTOOLBOX_HWACCEL",
)


def run(*args):
    try:
        # otool may emit raw bytes; escape them without dropping ASCII symbol names.
        return subprocess.check_output([str(arg) for arg in args], encoding="utf-8",
                                       errors="backslashreplace", stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        if error.output:
            print(error.output, file=sys.stderr)
        raise


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def verify_digest(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch: {path}: {actual} != {expected}")


def download(url, output):
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "qt-macos-store-source-fetch"})
            with urllib.request.urlopen(request, timeout=60) as response, output.open("wb") as stream:
                shutil.copyfileobj(response, stream)
            return
        except (OSError, urllib.error.URLError) as error:
            output.unlink(missing_ok=True)
            permanent = isinstance(error, urllib.error.HTTPError) and error.code not in (408, 429, 500, 502, 503, 504)
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            if permanent or attempt == 3:
                raise
            print(f"Source download retry {attempt + 1}/3: {url}: {error}", file=sys.stderr)
            time.sleep(2 ** attempt)


def check_ffmpeg(directory):
    text = "\n".join((directory / name).read_text() for name in ("config.h", "config_components.h"))
    missing = [name for name in FFMPEG_REQUIRED_FEATURES
               if not re.search(rf"(?m)^#define {name} 1$", text)]
    if missing:
        raise ValueError(f"Required FFmpeg capabilities disabled: {', '.join(missing)}")
    if re.search(r"(?m)^#define CONFIG_(GPL|NONFREE|OPENSSL|TRUEMOTION1_DECODER|LZMA|VULKAN|V4L2_M2M) 1$", text):
        raise ValueError("Unexpected FFmpeg feature enabled")
    print("FFmpeg configured capabilities: OK")


def ffmpeg_capabilities(lib):
    # FFmpeg 7: AVCodec, AVInputFormat and AVOutputFormat all start with const char *name.
    from ctypes import CDLL, POINTER, byref, c_char_p, c_int, c_void_p

    util = CDLL(str(lib / "libavutil.dylib"))
    codec = CDLL(str(lib / "libavcodec.dylib"))
    fmt = CDLL(str(lib / "libavformat.dylib"))
    util.av_version_info.restype = c_char_p
    result = {"version": util.av_version_info().decode()}
    for group, iterator, accept in (
        ("encoders", codec.av_codec_iterate, codec.av_codec_is_encoder),
        ("decoders", codec.av_codec_iterate, codec.av_codec_is_decoder),
        ("muxers", fmt.av_muxer_iterate, None),
        ("demuxers", fmt.av_demuxer_iterate, None),
    ):
        iterator.restype = POINTER(c_char_p)
        iterator.argtypes = [POINTER(c_void_p)]
        cursor = c_void_p()
        names = []
        while entry := iterator(byref(cursor)):
            if accept is None or accept(entry):
                names.append(entry[0].decode())
        result[group] = sorted(names)

    fmt.avio_enum_protocols.restype = c_char_p
    fmt.avio_enum_protocols.argtypes = [POINTER(c_void_p), c_int]
    for output, group in enumerate(("inputProtocols", "outputProtocols")):
        cursor = c_void_p()
        names = []
        while protocol := fmt.avio_enum_protocols(byref(cursor), output):
            names.append(protocol.decode())
        result[group] = sorted(names)
    util.av_hwdevice_get_type_name.restype = c_char_p
    device = 0
    devices = []
    while device := util.av_hwdevice_iterate_types(device):
        devices.append(util.av_hwdevice_get_type_name(device).decode())
    result["hardware"] = sorted(devices)
    return result


def check_media(lib):
    actual = ffmpeg_capabilities(lib)
    if actual["version"] != SOURCES["ffmpeg"]["version"]:
        raise ValueError("FFmpeg runtime version differs from source lock")
    for group, names in OFFICIAL["ffmpeg"].items():
        expected = names.split()
        found = actual[group]
        if found != expected:
            raise ValueError(f"FFmpeg {group}: missing {sorted(set(expected) - set(found))}, "
                             f"unexpected {sorted(set(found) - set(expected))}")
    print("FFmpeg version, codecs, formats, protocols and hardware backends: OK")


def check_linkage(name, linked):
    if name == "QtCore" and "/usr/lib/libz.1.dylib" not in linked:
        raise ValueError("QtCore must link system zlib")
    if name == "libffmpegmediaplugin.dylib":
        linked = [dep for dep in linked if dep.startswith("@rpath/lib") and dep != "@rpath/" + name]
    expected = OFFICIAL["ffmpegLinks"].get(name)
    if expected is not None and sorted(linked) != expected:
        raise ValueError(f"{name}: missing {sorted(set(expected) - set(linked))}, "
                         f"unexpected {sorted(set(linked) - set(expected))}")


def check_config():
    modules = CONFIG["modules"]
    staged = [m for group in CONFIG["stages"].values() for m in group]
    if OFFICIAL["qtVersion"] != CONFIG["qtVersion"] or set(modules) != set(OFFICIAL["summaries"]) | {"qtlanguageserver"}:
        raise ValueError("Qt version or module set differs from the official SDK")
    if staged != modules or len(set(modules)) != len(modules):
        raise ValueError("Stage order must match the unique module list")
    if CONFIG["architectures"] != ["x86_64", "arm64"]:
        raise ValueError("Universal builds require x86_64 first, then arm64")
    for name in modules + ["ffmpeg", "openssl", "nasm", "iodbc", "postgresql", "mimer",
                           "libclang", "llvm-license"]:
        source = SOURCES[name]
        if not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]):
            raise ValueError(f"Invalid source hash: {name}")
        if not source["url"].startswith("https://"):
            raise ValueError(f"Source must use HTTPS: {name}")
        if name in modules and source["version"] != CONFIG["qtVersion"]:
            raise ValueError(f"Qt module version mismatch: {name}")
    compare_settings("toolchain", OFFICIAL["toolchain"], {key: CONFIG[key] for key in OFFICIAL["toolchain"]})
    compare_settings("dependency versions", OFFICIAL["dependencyVersions"],
                     {k: SOURCES[k]["version"] for k in OFFICIAL["dependencyVersions"]})
    compare_settings("deployment targets", OFFICIAL["deploymentTargets"],
                     {"qt": CONFIG["minimumSystemVersion"], **CONFIG["dependencyTargets"]})
    for lines in OFFICIAL["summaries"].values():
        summary_items(lines)
    print("Configuration and source locks: OK")


def download_source(name):
    source = SOURCES[name]
    archive = WORK / "downloads" / Path(source["url"]).name
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        temporary = archive.with_suffix(archive.suffix + ".part")
        download(source["url"], temporary)
        verify_digest(temporary, source["sha256"])
        temporary.replace(archive)
    verify_digest(archive, source["sha256"])
    return archive


def pin_ffmpeg_version(source):
    # GitHub archives omit VERSION. Without it FFmpeg can read the SDK checkout's tag.
    version = SOURCES["ffmpeg"]["version"]
    if (source / "RELEASE").read_text().strip() != version:
        raise ValueError("FFmpeg RELEASE differs from the source lock")
    (source / "VERSION").write_text(version + "\n")


def fetch(name):
    archive = download_source(name)
    destination = WORK / "sources" / name
    if destination.exists():
        raise ValueError(f"Source directory already exists: {destination}")
    destination.mkdir(parents=True)
    with tarfile.open(archive) as package:
        # All pinned archives have one top-level source directory.
        names = {Path(member.name).parts[0] for member in package.getmembers() if member.name}
        if len(names) != 1:
            raise ValueError(f"Unexpected archive layout: {archive}")
        package.extractall(destination, filter="data")
    top = destination / names.pop()
    for child in top.iterdir():
        child.rename(destination / child.name)
    top.rmdir()
    if name == "ffmpeg":
        pin_ffmpeg_version(destination)
    archive.unlink()
    notices = SDK / "licenses" / name
    notices.mkdir(parents=True, exist_ok=True)
    for pattern in ("LICENSE*", "COPYING*", "NOTICE*", "LGPL*", "GPL*"):
        for path in destination.glob(pattern):
            if path.is_file():
                shutil.copy2(path, notices / path.name)
    if (destination / "LICENSES").is_dir():
        shutil.copytree(destination / "LICENSES", notices / "LICENSES", dirs_exist_ok=True)
    print(destination)


def merge_headers(intel, arm, output):
    intel_files = {p.relative_to(intel) for p in intel.rglob("*") if p.is_file()}
    arm_files = {p.relative_to(arm) for p in arm.rglob("*") if p.is_file()}
    if intel_files != arm_files:
        raise ValueError("Universal header sets differ")
    output.mkdir(parents=True, exist_ok=True)
    for relative in sorted(intel_files):
        a, b, target = intel / relative, arm / relative, output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if a.read_bytes() == b.read_bytes():
            shutil.copy2(a, target)
        else:
            for arch, source in (("x86_64", a), ("arm64", b)):
                child = target.parent / arch / target.name
                child.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, child)
            target.write_text(
                f'#if defined(__aarch64__) || defined(__arm64__)\n#include "arm64/{target.name}"\n'
                f'#elif defined(__x86_64__)\n#include "x86_64/{target.name}"\n'
                '#else\n#error Unsupported SDK architecture\n#endif\n')


def merge_dependency(name):
    intel = WORK / "dependencies" / name / "x86_64"
    arm = WORK / "dependencies" / name / "arm64"
    output = WORK / "sdk/inputs" / name
    merge_headers(intel / "include", arm / "include", output / "include")
    library = output / "lib"
    library.mkdir(parents=True, exist_ok=True)
    dylibs = {p.name for p in (intel / "lib").glob("*.dylib")}
    if not dylibs or dylibs != {p.name for p in (arm / "lib").glob("*.dylib")}:
        raise ValueError(f"Universal library sets differ: {name}")
    for filename in sorted(dylibs):
        a, b, target = intel / "lib" / filename, arm / "lib" / filename, library / filename
        if a.is_symlink():
            link = os.readlink(a)
            if link != os.readlink(b) or Path(link).is_absolute() or "/" in link:
                raise ValueError(f"Unexpected library symlink: {a}")
            target.symlink_to(link)
        else:
            run("lipo", "-create", a, b, "-output", target)
    # Keep pkg-config metadata usable after the SDK moves to another directory.
    for pc in (intel / "lib/pkgconfig").glob("*.pc"):
        target = library / "pkgconfig" / pc.name
        target.parent.mkdir(exist_ok=True)
        target.write_text(re.sub(r"(?m)^prefix=.*$", "prefix=${pcfiledir}/../..", pc.read_text()))


def macho_files(root):
    magic = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
             b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf"}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                if stream.read(4) in magic or path.suffix == ".a":
                    yield path


def dependencies(path, arch="all"):
    return [line.strip().split(" (compatibility version", 1)[0]
            for line in run("otool", "-arch", arch, "-L", path).splitlines()
            if " (compatibility version" in line]


# Only these exact plugin/client pairs are external in the macOS 6.10.1 SDK.
SQL_CLIENTS = {
    "plugins/sqldrivers/libqsqlodbc.dylib": "/opt/homebrew/opt/libiodbc/lib/libiodbc.2.dylib",
    "plugins/sqldrivers/libqsqlpsql.dylib": "/Applications/Postgres.app/Contents/Versions/14/lib/libpq.5.dylib",
    "plugins/sqldrivers/libqsqlmimer.dylib": "/usr/local/lib/libmimerapi.dylib",
}


def allowed_dependency(name):
    if "/PrivateFrameworks/" in name:
        return False
    return name.startswith(("/usr/lib/", "/System/Library/Frameworks/", "@rpath/", "@loader_path/"))


def normalize(root):
    for path in macho_files(root):
        if path.suffix == ".a":
            continue  # Universal static permission plugins have no install IDs or RPATH.
        headers = (line.split() for line in run("otool", "-hv", path).splitlines())
        types = {fields[4] for fields in headers if len(fields) > 4 and fields[0].startswith(("MH_MAGIC", "MH_CIGAM"))}
        if not types.intersection({"EXECUTE", "DYLIB", "BUNDLE"}):
            continue  # Relocatable objects and debug files have no runtime loading paths.
        # Frameworks may have resources and symlinks; only mutate the real Mach-O file.
        path.chmod(path.stat().st_mode | 0o200)
        relative = path.relative_to(root)
        ffmpeg = re.fullmatch(r"(lib(?:av|sw)\w+\.\d+)\.\d+\.\d+\.dylib", path.name)
        if "DYLIB" in types:
            name = str(relative.relative_to("lib")) if relative.parts[0] == "lib" else path.name
            if ffmpeg:
                name = ffmpeg[1] + ".dylib"
            run("install_name_tool", "-id", f"@rpath/{name}", path)
        for dependency in set(dependencies(path)):
            if dependency == SQL_CLIENTS.get(str(relative)):
                continue
            if dependency.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if dependency.startswith("/"):
                candidate = root / "lib" / Path(dependency).name
                if ".framework/" in dependency:
                    match = re.search(r"([^/]+\.framework/.*)$", dependency)
                    replacement = "@rpath/" + match.group(1)
                elif candidate.exists():
                    replacement = ("@loader_path/" if ffmpeg else "@rpath/") + candidate.name
                else:
                    raise ValueError(f"Unbundled dependency: {path}: {dependency}")
                run("install_name_tool", "-change", dependency, replacement, path)
        # Ensure every tool/plugin can find SDK libraries after relocation.
        rpath = "@loader_path/" + os.path.relpath(root / "lib", path.parent)
        commands = run("otool", "-l", path)
        for entry in set(re.findall(r"\bpath (.*?) \(offset \d+\)", commands)):
            if entry.startswith("/"):
                run("install_name_tool", "-delete_rpath", entry, path)
        if rpath not in commands:
            run("install_name_tool", "-add_rpath", rpath, path)
        run("codesign", "--force", "--sign", "-", path)


def check_private_apis(imports, selectors):
    found = PRIVATE_SYMBOLS.intersection(imports.split())
    found.update(PRIVATE_SELECTORS.intersection(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", selectors)))
    if found:
        raise ValueError(f"Known Apple private API references: {sorted(found)}")


def selector_references(metadata):
    sections = re.findall(r"Contents of \([^\n]*__objc_selrefs\) section\n(.*?)(?=\nContents of |\Z)",
                          metadata, re.S)
    return "\n".join(section.strip() for section in sections)


def binary_target(name):
    if re.fullmatch(r"lib(?:avcodec|avformat|avutil|swscale|swresample)(?:\.\d+){3}\.dylib", name):
        return CONFIG["dependencyTargets"]["ffmpeg"]
    if name in ("libssl.3.dylib", "libcrypto.3.dylib"):
        return CONFIG["dependencyTargets"]["openssl"]
    return CONFIG["minimumSystemVersion"]


def check_minos(load_commands, minimum, *, exact=False, sdk_version=None):
    if sdk_version:
        versions = re.findall(r"(?m)^\s*sdk (\S+)", load_commands)
        if versions != [sdk_version]:
            raise ValueError(f"Expected macOS SDK {sdk_version}, got {versions}")
    values = []
    for block in re.split(r"(?=\bcmd LC_)", load_commands):
        field = "minos" if block.startswith("cmd LC_BUILD_VERSION") else "version"
        if block.startswith(("cmd LC_BUILD_VERSION", "cmd LC_VERSION_MIN_MACOSX")):
            values.extend(re.findall(rf"\b{field} (\d+\.\d+(?:\.\d+)?)", block))
    if not values:
        raise ValueError("Missing minimum macOS load command")
    limit = tuple(int(n) for n in minimum.split("."))
    limit += (0,) * (3 - len(limit))
    for value in values:
        actual = tuple(int(n) for n in value.split("."))
        actual += (0,) * (3 - len(actual))
        if actual > limit or (exact and actual != limit):
            raise ValueError(f"Library minimum macOS {value} violates target {minimum}")


def check_appstore_feature(root):
    header = root / "lib/QtCore.framework/Headers/qconfig.h"
    if not header.is_file():
        raise ValueError(f"Missing QtCore framework configuration header: {header}")
    config = header.read_text()
    if not re.search(r"#define QT_FEATURE_appstore_compliant 1\b", config):
        raise ValueError("appstore-compliant is not enabled")
    if not re.search(r"(?m)^#define QT_APPLE_NO_PRIVATE_APIS$", config):
        raise ValueError("Missing QT_APPLE_NO_PRIVATE_APIS")


def summary_items(lines):
    # Qt appends multi-line diagnostics to config.summary. Preserve the option
    # section: e.g. MMRenderer is listed under both audio backends and plugins.
    sections = []
    diagnostic = False
    items = {}
    for raw in lines:
        line = " ".join(re.sub(r" \.{2,} ", " ", raw.strip()).split())
        if not line:
            continue
        if line.startswith(("FATAL ERROR:", "ERROR:")):
            raise ValueError(line)
        if line.startswith(("Note:", "WARNING:")):
            print(line, file=sys.stderr)
            diagnostic = True
            continue
        if diagnostic and not (re.search(r" \.{2,} ", raw) or line.endswith((" yes", " no"))):
            print(line, file=sys.stderr)
            continue
        diagnostic = False
        depth = len(raw) - len(raw.lstrip())
        while sections and sections[-1][0] >= depth:
            sections.pop()
        if line.endswith(":"):
            sections.append((depth, line))
            continue
        if line.endswith((" yes", " no")):
            name, value = line.rsplit(" ", 1)
        else:
            name = next((k for k in ("Building for:", "Compiler:", "Mode", "x86 Intrinsics",
                                     "Build parts", "Tracing backend", "Styles")
                         if line.startswith(k + " ")), None)
            if not name:
                raise ValueError(f"Unexpected configuration item: {line}")
            value = line[len(name):].strip()
        key = " ".join([s for _, s in sections] + [name])
        if key in items:
            raise ValueError(f"Duplicate configuration item: {key}")
        items[key] = value
    return items


def compare_settings(label, expected, actual):
    if expected != actual:
        changes = [f"{key}: expected {expected.get(key)!r}, got {actual.get(key)!r}"
                   for key in sorted(expected.keys() | actual.keys()) if expected.get(key) != actual.get(key)]
        raise ValueError(f"{label} configuration differs:\n" + "\n".join(changes))


def check_summary(module, path):
    if module == "qtlanguageserver":
        return  # Private build dependency, absent from the official delivery.
    expected = summary_items(OFFICIAL["summaries"][module])
    if module == "qtbase":
        expected["Build options: App store compliance"] = "yes"
        expected["Qt Core: Defaulting legacy IPC to POSIX"] = "yes"
    compare_settings(module, expected, summary_items(path.read_text().splitlines()))


def public_macros(root):
    result = {}
    for pattern in ("lib/*.framework/Headers/*config.h", "include/Qt*/*config.h"):
        for path in sorted(root.glob(pattern)):
            macros = dict(re.findall(
                r"(?m)^#define[ \t]+(QT_FEATURE_\w+|QT_NO_\w+|QT_VERSION_STR|QT_POSIX_IPC|"
                r"QT_APPLE_NO_PRIVATE_APIS|QT_LINKED_OPENSSL)\b[ \t]*(.*)$", path.read_text()))
            if macros:
                result[str(path.relative_to(root))] = macros
    return result


def check_public_macros(root):
    expected = {path: macros.copy() for path, macros in OFFICIAL["publicMacros"].items()}
    core = "lib/QtCore.framework/Headers/"
    expected[core + "qconfig.h"].update(QT_FEATURE_appstore_compliant="1", QT_APPLE_NO_PRIVATE_APIS="")
    expected[core + "qtcore-config.h"]["QT_POSIX_IPC"] = ""
    actual = public_macros(root)
    for path in sorted(expected.keys() | actual.keys()):
        compare_settings(path, expected.get(path, {}), actual.get(path, {}))


def check_inventory(root):
    for pattern, expected in OFFICIAL["inventory"].items():
        actual = {str(path.relative_to(root)) for path in root.glob(pattern)
                  if (path.is_file() if pattern.endswith((".dylib", ".a", "qmldir")) else path.exists())}
        missing, extra = set(expected) - actual, actual - set(expected)
        if missing or extra:
            raise ValueError(f"{pattern}: missing {sorted(missing)}, unexpected {sorted(extra)}")
    for path in root.rglob("*"):
        if re.match(r"lib(?:pq|mimerapi|iodbc|ssl|crypto)[.]", path.name):
            raise ValueError(f"External client bundled: {path}")
    for module in OFFICIAL["summaries"]:
        check_summary(module, root / f"config_{module}.summary")


def audit(root):
    check_inventory(root)
    check_appstore_feature(root)
    check_public_macros(root)
    for component in ("Charts", "Quick3D", "QuickTimeline", "SpatialAudio", "WebSockets",
                      "Core", "Gui", "Network", "Sql", "Concurrent", "Test", "Qml", "Quick",
                      "QuickControls2", "OpenGL", "Svg", "Multimedia", "LinguistTools"):
        if not (root / f"lib/cmake/Qt6{component}/Qt6{component}Config.cmake").is_file():
            raise ValueError(f"Missing Qt component: {component}")
    for name in SOURCES.keys() - {"postgresql", "mimer", "llvm-license"}:
        if not any(path.is_file() for path in (root / "licenses" / name).rglob("*")):
            raise ValueError(f"Missing source license notices: {name}")
    audit_binaries(root)


def audit_binaries(root):
    if (root / "lib/QtCore.framework").exists():
        check_appstore_feature(root)
    records = []
    paths = list(macho_files(root))
    if not paths:
        raise ValueError("SDK has no Mach-O binaries")
    for path in paths:
        arches = run("lipo", "-archs", path).split()
        if set(arches) != set(CONFIG["architectures"]):
            raise ValueError(f"Not universal: {path}: {arches}")
        for arch in CONFIG["architectures"]:
            commands = run("otool", "-arch", arch, "-l", path)
            target = binary_target(path.name)
            framework = f"{path.name}.framework" in path.parts
            strict = framework or target != CONFIG["minimumSystemVersion"]
            try:
                check_minos(commands, target, exact=strict, sdk_version=CONFIG["macosSdkVersion"] if strict else None)
            except ValueError as error:
                raise ValueError(f"{path} ({arch}): {error}") from error
            if re.search(r"\bpath /", commands):
                raise ValueError(f"Absolute RPATH: {path}")
            imports = run("nm", "-arch", arch, "-u", path)
            # Objective-C selector refs, not arbitrary strings in the binary.
            objc = run("otool", "-arch", arch, "-ov", path)
            selectors = selector_references(objc)
            check_private_apis(imports, selectors)
            linked = dependencies(path, arch)
            try:
                check_linkage(path.name, linked)
            except ValueError as error:
                raise ValueError(f"Dependency mismatch: {path} ({arch}): {error}") from error
            client = SQL_CLIENTS.get(str(path.relative_to(root)))
            if client and client not in linked:
                raise ValueError(f"Missing SQL dependency: {path} ({arch}): {client}")
            for dependency in linked:
                if dependency == client:
                    continue
                if root != WORK / "sdk/inputs/openssl" and re.match(
                        r"lib(?:ssl|crypto|pq|mimerapi|iodbc)[.]", Path(dependency).name):
                    raise ValueError(f"Unexpected client dependency: {path} ({arch}): {dependency}")
                if not allowed_dependency(dependency):
                    raise ValueError(f"External/private dependency: {path} ({arch}): {dependency}")
                if dependency.startswith("@rpath/") and not (root / "lib" / dependency[7:]).exists():
                    # Plugin install IDs are returned by otool -L alongside actual dependencies.
                    if dependency != "@rpath/" + path.name:
                        raise ValueError(f"Unresolved bundled dependency: {path} ({arch}): {dependency}")
                if dependency.startswith("@loader_path/") and not (path.parent / dependency[13:]).exists():
                    raise ValueError(f"Unresolved loader dependency: {path} ({arch}): {dependency}")
        records.append({"path": str(path.relative_to(root)), "architectures": arches,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    write_json(root / "metadata/binary-audit.json", records)
    print(f"SDK audit: {len(records)} universal Mach-O files OK")


def validate_archive(archive, sdk):
    expected = {str(path.relative_to(sdk.parent)): path for path in (sdk, *sdk.rglob("*"))}
    with tarfile.open(archive, "r:gz") as package:
        # Read each payload as its header arrives. Backward seeks replay gzip from the start.
        for member in package:
            name = member.name.rstrip("/")
            path = expected.pop(name, None)
            if path is None:
                raise ValueError(f"Unexpected or duplicate archive entry: {name}")
            if path.is_symlink():
                if not member.issym() or member.linkname != os.readlink(path):
                    raise ValueError(f"Archive symlink mismatch: {name}")
            elif path.is_file():
                if not member.isfile() or member.size != path.stat().st_size:
                    raise ValueError(f"Archive contents mismatch: {name}")
                if (member.mode & 0o111) != (path.stat().st_mode & 0o111):
                    raise ValueError(f"Archive executable permissions mismatch: {name}")
                with package.extractfile(member) as stream, path.open("rb") as original:
                    if hashlib.file_digest(stream, "sha256").digest() != hashlib.file_digest(original, "sha256").digest():
                        raise ValueError(f"Archive contents corrupted: {name}")
        if expected:
            raise ValueError(f"Archive contents missing: {next(iter(expected))}")
    print("Archive contents, symlinks and executable permissions: OK")


def package():
    audit(SDK)
    metadata = SDK / "metadata"
    write_json(metadata / "manifest.json", {
        "sdkVersion": CONFIG["sdkVersion"], "qtVersion": CONFIG["qtVersion"],
        "os": "macos", "architectures": CONFIG["architectures"],
        "minimumSystemVersion": CONFIG["minimumSystemVersion"], "appstoreCompliant": True,
        "configuration": "RelWithDebInfo", "libraryType": "shared-framework",
        "externalSqlClients": SQL_CLIENTS, "dependencyTargets": CONFIG["dependencyTargets"],
        "sources": SOURCES, "repositoryCommit": run("git", "-C", ROOT, "rev-parse", "HEAD").strip(),
        "githubRunId": os.environ.get("GITHUB_RUN_ID"),
        "runnerImage": os.environ.get("ImageVersion"),
        "verification": {"staticAudit": "passed", "relocationSmoke": "pending", "appleReview": "not-run"},
    })
    for source in (ROOT / "config").iterdir():
        shutil.copy2(source, metadata / source.name)
    name = f'qt-{CONFIG["qtVersion"]}-macos-store-universal-v{CONFIG["sdkVersion"]}.tar.gz'
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    # macOS tar otherwise adds AppleDouble entries for extended attributes.
    run("env", "COPYFILE_DISABLE=1", "tar", "-C", SDK.parent, "-czf", output / name, "macos-store")
    validate_archive(output / name, SDK)
    digest = hashlib.sha256((output / name).read_bytes()).hexdigest()
    (output / (name + ".sha256")).write_text(f"{digest}  {name}\n")
    write_json(output / "artifact-index.json", {"sdkVersion": CONFIG["sdkVersion"],
               "qtVersion": CONFIG["qtVersion"], "archive": name, "sha256": digest,
               "os": "macos", "architectures": CONFIG["architectures"]})
    print(output / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    sub.add_parser("package")
    summary = sub.add_parser("check-summary")
    summary.add_argument("module", choices=CONFIG["modules"])
    summary.add_argument("path", type=Path)
    for name in ("fetch", "download", "merge"):
        child = sub.add_parser(name)
        child.add_argument("name", choices=list(SOURCES))
    for name in ("normalize", "audit", "audit-binaries", "check-ffmpeg", "check-media"):
        child = sub.add_parser(name)
        child.add_argument("root", type=Path)
    args = parser.parse_args()
    if args.command == "check":
        check_config()
    elif args.command == "check-summary":
        check_summary(args.module, args.path)
    elif args.command == "download":
        print(download_source(args.name))
    elif args.command == "fetch":
        fetch(args.name)
    elif args.command == "merge":
        merge_dependency(args.name)
    elif args.command == "normalize":
        normalize(args.root.resolve())
    elif args.command == "audit":
        audit(args.root.resolve())
    elif args.command == "audit-binaries":
        audit_binaries(args.root.resolve())
    elif args.command == "check-media":
        check_media(args.root.resolve())
    elif args.command == "check-ffmpeg":
        check_ffmpeg(args.root.resolve())
    elif args.command == "package":
        package()


if __name__ == "__main__":
    main()
