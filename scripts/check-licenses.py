#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check package licensing metadata and per-package REUSE compliance."""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PKGS_DIR = "pkgs"
LICENSE_MARKERS = ("LICENSE", "REUSE.toml", "LICENSES")


def package_dirs(repo: Path) -> list[str]:
    root = repo / PKGS_DIR
    if not root.is_dir():
        return []
    return sorted(
        path.name
        for path in root.iterdir()
        if path.is_dir() and (path / "PKGBUILD").is_file()
    )


def authored_packages(repo: Path) -> list[str]:
    """Return packages carrying per-package licensing metadata."""
    return [
        package
        for package in package_dirs(repo)
        if any(
            (repo / PKGS_DIR / package / marker).exists() for marker in LICENSE_MARKERS
        )
    ]


def layout_errors(package_dir: Path, package: str) -> list[str]:
    errors = []
    if not (package_dir / "LICENSE").is_file():
        errors.append(f"{package}: missing LICENSE")
    if not (package_dir / "REUSE.toml").is_file():
        errors.append(f"{package}: missing REUSE.toml")
    link = package_dir / "LICENSES" / "0BSD.txt"
    if not link.is_symlink():
        errors.append(f"{package}: LICENSES/0BSD.txt must be a symlink to ../LICENSE")
    else:
        target = os.readlink(link)
        if target != "../LICENSE":
            errors.append(
                f"{package}: LICENSES/0BSD.txt points to {target!r}, "
                "expected '../LICENSE'"
            )
    return errors


def reuse_errors(package_dir: Path, package: str) -> list[str]:
    try:
        result = subprocess.run(
            ["reuse", "lint", "--lines"],
            cwd=package_dir,
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError as error:
        return [f"{package}: failed to run reuse: {error}"]
    if result.returncode == 0:
        return []
    detail = result.stdout.strip() or result.stderr.strip()
    if not detail:
        detail = f"reuse lint exited with {result.returncode}"
    return [f"{package}: reuse lint failed:\n{detail}"]


def check_package(package_dir: Path, package: str) -> list[str]:
    errors = layout_errors(package_dir, package)
    if errors:
        return errors
    return reuse_errors(package_dir, package)


def check_repository(repo: Path) -> list[str]:
    errors = []
    with tempfile.TemporaryDirectory(prefix="check-licenses-") as directory:
        prefix = f"{directory}{os.sep}"
        result = subprocess.run(
            ["git", "checkout-index", "--all", "--prefix", prefix],
            cwd=repo,
            check=False,
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit status {result.returncode}"
            return [f"git checkout-index failed: {detail}"]

        snapshot = Path(directory)
        packages = authored_packages(snapshot)
        if not packages:
            return []

        def check(package: str) -> list[str]:
            package_dir = snapshot / PKGS_DIR / package
            if not package_dir.is_dir():
                return [f"{package}: licensing files are not in the index"]
            return check_package(package_dir, package)

        with ThreadPoolExecutor(max_workers=min(8, len(packages))) as executor:
            for package_errors in executor.map(check, packages):
                errors.extend(package_errors)
    return errors


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    errors = check_repository(repo)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print("All package license checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
