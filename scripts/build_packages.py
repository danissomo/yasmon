#!/usr/bin/env python3
"""Package the Nuitka executable for Debian or Arch Linux."""

from __future__ import annotations

import argparse
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXECUTABLE = ROOT / "dist" / "native" / "yasmon"
OUTPUT = ROOT / "dist" / "packages"


def project_metadata() -> tuple[str, str]:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[project\]\s*(.*?)(?=^\[|\Z)", text)
    if match is None:
        raise SystemExit("Could not find [project] metadata in pyproject.toml.")
    fields = match.group(1)
    name = re.search(r'(?m)^name\s*=\s*"([^"]+)"\s*$', fields)
    version = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', fields)
    if name is None or version is None:
        raise SystemExit("Project name or version is missing from pyproject.toml.")
    return name.group(1), version.group(1)


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SystemExit(f"Required package tool '{name}' is not installed.")
    return path


def require_executable() -> None:
    if not EXECUTABLE.is_file():
        raise SystemExit(
            f"Missing {EXECUTABLE}. Build the native executable first; "
            "see the README."
        )


def deb_architecture() -> str:
    dpkg = require_tool("dpkg")
    return subprocess.check_output(
        [dpkg, "--print-architecture"], text=True
    ).strip()


def build_deb(name: str, version: str) -> Path:
    dpkg_deb = require_tool("dpkg-deb")
    architecture = deb_architecture()
    OUTPUT.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="yasmon-deb-") as temp_dir:
        root = Path(temp_dir)
        package_root = root / "package"
        control_dir = package_root / "DEBIAN"
        binary_dir = package_root / "usr" / "bin"
        control_dir.mkdir(parents=True)
        binary_dir.mkdir(parents=True)
        shutil.copy2(EXECUTABLE, binary_dir / name)
        (binary_dir / name).chmod(0o755)
        (control_dir / "control").write_text(
            f"Package: {name}\n"
            f"Version: {version}\n"
            "Section: utils\n"
            "Priority: optional\n"
            f"Architecture: {architecture}\n"
            "Depends: libc6\n"
            "Maintainer: yasmon contributors <noreply@localhost>\n"
            "Description: Yet Another System Monitor\n"
            " A terminal system monitor for CPU, memory, and GPU metrics.\n",
            encoding="utf-8",
        )
        destination = OUTPUT / f"{name}_{version}_{architecture}.deb"
        subprocess.run(
            [dpkg_deb, "--build", "--root-owner-group", str(package_root), str(destination)],
            check=True,
        )
    return destination


def arch_architecture() -> str:
    architecture = platform.machine()
    supported = {"x86_64", "aarch64"}
    if architecture not in supported:
        raise SystemExit(
            f"Unsupported Arch package architecture '{architecture}'. "
            f"Supported architectures: {', '.join(sorted(supported))}."
        )
    return architecture


def native_package_format() -> str:
    os_release = platform.freedesktop_os_release()
    identifiers = {os_release.get("ID", "").lower()}
    identifiers.update(os_release.get("ID_LIKE", "").lower().split())
    if identifiers & {"arch", "cachyos", "endeavouros", "manjaro"}:
        return "pacman"
    if identifiers & {"debian", "ubuntu", "linuxmint", "pop"}:
        return "deb"
    raise SystemExit(
        "Could not detect a Debian- or Arch-based distribution. "
        "Select --format deb or --format pacman explicitly."
    )


def build_pacman(name: str, version: str) -> Path:
    makepkg = require_tool("makepkg")
    architecture = arch_architecture()
    OUTPUT.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="yasmon-arch-") as temp_dir:
        build_dir = Path(temp_dir)
        staged_binary = build_dir / name
        shutil.copy2(EXECUTABLE, staged_binary)
        staged_binary.chmod(0o755)
        checksum = subprocess.check_output(
            ["sha256sum", str(staged_binary)], text=True
        ).split()[0]
        (build_dir / "PKGBUILD").write_text(
            f"pkgname={name}\n"
            f"pkgver={version}\n"
            "pkgrel=1\n"
            "pkgdesc='Yet Another System Monitor'\n"
            f"arch=('{architecture}')\n"
            "license=('unknown')\n"
            "depends=('glibc')\n"
            f"source=('{name}')\n"
            f"sha256sums=('{checksum}')\n"
            "package() {\n"
            f"    install -Dm755 \"$srcdir/{name}\" \"$pkgdir/usr/bin/{name}\"\n"
            "}\n",
            encoding="utf-8",
        )
        subprocess.run(
            [makepkg, "--nodeps", "--noconfirm", "--force"],
            cwd=build_dir,
            check=True,
        )
        packages = list(build_dir.glob(f"{name}-{version}-1-{architecture}.pkg.tar.*"))
        if len(packages) != 1:
            raise SystemExit(
                f"Expected one built Arch package in {build_dir}, found {len(packages)}."
            )
        destination = OUTPUT / packages[0].name
        shutil.copy2(packages[0], destination)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Package dist/native/yasmon for Debian or Arch Linux."
    )
    parser.add_argument(
        "--format", choices=("native", "deb", "pacman", "all"), default="native",
        help="package format to build (default: native format for this distribution)",
    )
    args = parser.parse_args()
    require_executable()
    name, version = project_metadata()

    builders = {
        "deb": build_deb,
        "pacman": build_pacman,
    }
    formats = (
        ("deb", "pacman") if args.format == "all"
        else (native_package_format() if args.format == "native" else args.format,)
    )
    outputs = [builders[format_name](name, version) for format_name in formats]
    for package in outputs:
        print(f"Built {package}")


if __name__ == "__main__":
    main()
