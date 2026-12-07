"""Single-source version sync & verification utility for CopyShift metadata files."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
META_FILE = ROOT / "app" / "meta.py"
VER_INFO_FILE = ROOT / "version_info.txt"
MANIFEST_FILE = ROOT / "CopyShift.manifest"
ISS_FILE = ROOT / "installer" / "CopyShift.iss"


def _parse_ver(raw: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", raw.strip().lstrip("vV"))
    if not m:
        raise ValueError(f"Expected X.Y.Z semver, got: {raw!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def read_meta_version() -> str:
    txt = META_FILE.read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', txt, re.M)
    if not m:
        raise RuntimeError(f"APP_VERSION not found in {META_FILE}")
    return m.group(1)


def check_sync() -> list[str]:
    ver = read_meta_version()
    a, b, c = _parse_ver(ver)
    errors: list[str] = []

    meta_txt = META_FILE.read_text(encoding="utf-8")
    if f"APP_VERSION_TUPLE = ({a}, {b}, {c}, 0)" not in meta_txt:
        errors.append(f"{META_FILE.name}: APP_VERSION_TUPLE != ({a}, {b}, {c}, 0)")

    vi_txt = VER_INFO_FILE.read_text(encoding="utf-8")
    for expected in (
        f"filevers=({a}, {b}, {c}, 0)",
        f"prodvers=({a}, {b}, {c}, 0)",
        f"StringStruct('FileVersion', '{ver}.0')",
        f"StringStruct('ProductVersion', '{ver}')",
    ):
        if expected not in vi_txt:
            errors.append(f"{VER_INFO_FILE.name}: missing {expected}")

    man_txt = MANIFEST_FILE.read_text(encoding="utf-8")
    if f'version="{ver}.0"' not in man_txt:
        errors.append(f"{MANIFEST_FILE.name}: missing version=\"{ver}.0\"")

    iss_txt = ISS_FILE.read_text(encoding="utf-8")
    if f'#define MyAppVersion "{ver}"' not in iss_txt:
        errors.append(f"{ISS_FILE.name}: missing #define MyAppVersion \"{ver}\"")

    return errors


def bump_all(new_ver: str) -> None:
    a, b, c = _parse_ver(new_ver)
    ver = f"{a}.{b}.{c}"

    meta_txt = META_FILE.read_text(encoding="utf-8")
    meta_txt = re.sub(r'^APP_VERSION\s*=\s*"\d+\.\d+\.\d+"', f'APP_VERSION = "{ver}"', meta_txt, flags=re.M)
    meta_txt = re.sub(
        r"^APP_VERSION_TUPLE\s*=\s*\(\d+,\s*\d+,\s*\d+,\s*\d+\)",
        f"APP_VERSION_TUPLE = ({a}, {b}, {c}, 0)",
        meta_txt,
        flags=re.M,
    )
    META_FILE.write_text(meta_txt, encoding="utf-8")

    vi_txt = VER_INFO_FILE.read_text(encoding="utf-8")
    vi_txt = re.sub(r"filevers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)", f"filevers=({a}, {b}, {c}, 0)", vi_txt)
    vi_txt = re.sub(r"prodvers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)", f"prodvers=({a}, {b}, {c}, 0)", vi_txt)
    vi_txt = re.sub(r"StringStruct\('FileVersion',\s*'[^']+'\)", f"StringStruct('FileVersion', '{ver}.0')", vi_txt)
    vi_txt = re.sub(r"StringStruct\('ProductVersion',\s*'[^']+'\)", f"StringStruct('ProductVersion', '{ver}')", vi_txt)
    VER_INFO_FILE.write_text(vi_txt, encoding="utf-8")

    man_txt = MANIFEST_FILE.read_text(encoding="utf-8")
    man_txt = re.sub(r'version="\d+\.\d+\.\d+\.\d+"', f'version="{ver}.0"', man_txt, count=1)
    MANIFEST_FILE.write_text(man_txt, encoding="utf-8")

    iss_txt = ISS_FILE.read_text(encoding="utf-8")
    iss_txt = re.sub(r'#define MyAppVersion "\d+\.\d+\.\d+"', f'#define MyAppVersion "{ver}"', iss_txt)
    ISS_FILE.write_text(iss_txt, encoding="utf-8")


def main() -> int:
    args = sys.argv[1:]
    if not args or args == ["--check"]:
        errs = check_sync()
        if errs:
            print("VERSION SYNC MISMATCH:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print(f"VERSION SYNC OK: {read_meta_version()}")
        return 0

    bump_all(args[0])
    errs = check_sync()
    if errs:
        print("BUMP VERIFICATION FAILED:", errs)
        return 1
    print(f"Bumped all CopyShift metadata files to {read_meta_version()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
