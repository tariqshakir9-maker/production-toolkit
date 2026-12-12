"""Mac build step: make every package inside the app use its OWN copy of a shared library.

    python app/clearline_mac/own_libs.py dist/Clearline.app

Pillow and PyAV each bring a library called libharfbuzz.0.dylib (and may share other names), built
differently. PyInstaller points every part at "@rpath/<name>", and one name can only lead to one file,
so Pillow's font code was handed PyAV's copy, which lacks what it needs: the window could not draw its
own lettering and never opened (first seen on the real Mac build of 2026-12-12).

For every library name that two or more packages bring, each package's own files are pointed at that
package's own copy by its place in the app ("@loader_path/..."), and each copy gets a name of its own,
so the Mac can never mix them up. Must run before the app is sealed (codesign).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def is_macho(p: Path) -> bool:
    if p.is_symlink() or not p.is_file() or p.suffix not in (".so", ".dylib"):
        return False
    with open(p, "rb") as fh:
        return fh.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xce\xfa\xed\xfe", b"\xbe\xba\xfe\xca")


def deps(p: Path) -> list[str]:
    return [line.split(" (")[0].strip() for line in sh("otool", "-L", str(p)).splitlines()[1:] if line.strip()]


def main(app: str) -> int:
    fw = Path(app) / "Contents" / "Frameworks"
    homes = {d.parent.name: d for d in sorted(fw.glob("*/__dot__dylibs")) if d.is_dir()}
    owners: dict[str, list[str]] = {}
    for pkg, d in homes.items():
        for f in d.iterdir():
            if is_macho(f):
                owners.setdefault(f.name, []).append(pkg)
    shared = {name: pkgs for name, pkgs in owners.items() if len(pkgs) > 1}
    print(f"packages with their own libraries: {', '.join(homes) or 'none'}")
    if not shared:
        print("no library name is brought by two packages: nothing to do")
        return 0
    changed = 0
    for name, pkgs in sorted(shared.items()):
        print(f"{name}: brought by {', '.join(pkgs)}")
    for pkg, home in homes.items():
        mine = {name for name, pkgs in shared.items() if pkg in pkgs}
        if not mine:
            continue
        for name in mine:                    # a name of its own for each copy
            subprocess.run(["install_name_tool", "-id", f"@rpath/{pkg}/__dot__dylibs/{name}", str(home / name)],
                           check=True, capture_output=True)
        for f in sorted((fw / pkg).rglob("*")):
            if not is_macho(f):
                continue
            for dep in deps(f):
                base = dep.rsplit("/", 1)[-1]
                if base in mine and dep.startswith("@") and not (f.parent == home and f.name == base):
                    rel = os.path.relpath(home / base, f.parent)
                    subprocess.run(["install_name_tool", "-change", dep, f"@loader_path/{rel}", str(f)],
                                   check=True, capture_output=True)
                    print(f"  {f.relative_to(fw)}: {dep} -> @loader_path/{rel}")
                    changed += 1
    print(f"{changed} links now lead to the package's own copy")
    # a link at the top of the app that leads to one of these names would still be shared by anything else
    for name, pkgs in shared.items():
        top = fw / name
        if top.is_symlink():
            print(f"  (top-level {name} leads to {os.readlink(top)}; parts outside {', '.join(pkgs)} would get that one)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dist/Clearline.app"))
