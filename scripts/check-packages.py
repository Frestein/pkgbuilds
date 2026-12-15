#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check package metadata, scope lists, and .SRCINFO freshness."""

import argparse
import ast
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PKGS_DIR = "pkgs"
NON_PACKAGE_SCOPES = {"nvchecker"}
FORBIDDEN_NVCHECKER_KEYS = {"keyfile", "httptoken", "token"}


def package_dirs(repo: Path) -> list[str]:
    root = repo / PKGS_DIR
    if not root.is_dir():
        return []
    return sorted(
        path.name
        for path in root.iterdir()
        if path.is_dir() and (path / "PKGBUILD").is_file()
    )


def publish_packages(repo: Path) -> list[str]:
    tree = ast.parse((repo / "scripts/publish-aur.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "PACKAGES"
            for target in node.targets
        ):
            return list(ast.literal_eval(node.value))
    raise ValueError("PACKAGES is not defined in scripts/publish-aur.py")


def canonical_scopes(repo: Path) -> list[str]:
    text = (repo / "docs/tooling.org").read_text(encoding="utf-8")
    block = text.split("#+name: canonical-scopes", 1)[1].split("#+end_src", 1)[0]
    return re.findall(r'^\s*"([^"]+)",\s*$', block, re.MULTILINE)


def prek_scopes(repo: Path) -> list[str]:
    data = tomllib.loads((repo / "prek.toml").read_text(encoding="utf-8"))
    for repo_config in data.get("repos", []):
        for hook in repo_config.get("hooks", []):
            if hook.get("id") != "conventional-pre-commit":
                continue
            for argument in hook.get("args", []):
                if argument.startswith("--scopes="):
                    return argument.removeprefix("--scopes=").split(",")
    return []


def documented_packages(repo: Path) -> list[str]:
    text = (repo / "docs/aur-publish.org").read_text(encoding="utf-8")
    section = text.split("* Packages", 1)[1].split("\n*", 1)[0]
    packages = []
    for line in section.splitlines():
        if line.startswith("- "):
            packages.extend(item.strip() for item in line[2:].split(","))
    return packages


def duplicates(items: list[str]) -> list[str]:
    return sorted({item for item in items if items.count(item) > 1})


def compare(label: str, expected: set[str], actual: list[str]) -> list[str]:
    errors = []
    actual_set = set(actual)
    missing = sorted(expected - actual_set)
    extra = sorted(actual_set - expected)
    repeated = duplicates(actual)
    if missing:
        errors.append(f"{label}: missing: {', '.join(missing)}")
    if extra:
        errors.append(f"{label}: unexpected: {', '.join(extra)}")
    if repeated:
        errors.append(f"{label}: duplicates: {', '.join(repeated)}")
    return errors


def check_nvchecker(repo: Path, packages: list[str]) -> list[str]:
    errors = []
    for package in packages:
        config_path = repo / PKGS_DIR / package / ".nvchecker.toml"
        if not config_path.is_file():
            continue
        try:
            data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as error:
            errors.append(f"{package}: invalid .nvchecker.toml: {error}")
            continue
        if set(data) != {package}:
            sections = ", ".join(sorted(data)) or "none"
            errors.append(
                f"{package}: .nvchecker.toml sections are {sections}; "
                f"expected only {package}"
            )
        section = data.get(package, {})
        if isinstance(section, dict):
            for key in sorted(FORBIDDEN_NVCHECKER_KEYS & set(section)):
                errors.append(f"{package}: .nvchecker.toml must not set {key}")
    return errors


def pkgbuild_indentation_errors(repo: Path, package: str) -> list[str]:
    errors = []
    depth = 0
    for number, line in enumerate(
        (repo / PKGS_DIR / package / "PKGBUILD")
        .read_text(encoding="utf-8")
        .splitlines(),
        1,
    ):
        stripped = line.lstrip(" \t")
        if not stripped:
            continue
        if depth > 0 and line[:1].isspace():
            indent = line[: len(line) - len(stripped)]
            if " " in indent:
                errors.append(
                    f"{package}: PKGBUILD line {number}: use tabs for indentation"
                )
        if stripped.endswith("{"):
            depth += 1
        elif stripped.startswith("}"):
            depth = max(0, depth - 1)
    return errors


def check_repository(repo: Path) -> list[str]:
    packages = package_dirs(repo)
    if not packages:
        return [f"no packages with PKGBUILD found under {PKGS_DIR}/"]

    errors = []
    errors.extend(compare("PACKAGES", set(packages), publish_packages(repo)))
    scopes = canonical_scopes(repo)
    errors.extend(
        compare(
            "canonical scopes",
            set(packages) | NON_PACKAGE_SCOPES,
            scopes,
        )
    )
    errors.extend(compare("prek.toml scopes", set(scopes), prek_scopes(repo)))
    errors.extend(
        compare("docs/aur-publish.org", set(packages), documented_packages(repo))
    )

    for package in packages:
        if not (repo / PKGS_DIR / package / ".SRCINFO").is_file():
            errors.append(f"{package}: missing .SRCINFO")
        errors.extend(pkgbuild_indentation_errors(repo, package))
    errors.extend(check_nvchecker(repo, packages))
    return errors


def srcinfo_errors(package_dir: Path, package: str) -> list[str]:
    target = package_dir / ".SRCINFO"
    if not target.is_file():
        return [f"{package}: missing .SRCINFO"]
    try:
        result = subprocess.run(
            ["makepkg", "--printsrcinfo"],
            cwd=package_dir,
            check=False,
            text=True,
            capture_output=True,
        )
    except OSError as error:
        return [f"{package}: failed to run makepkg: {error}"]
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        return [f"{package}: makepkg --printsrcinfo failed: {detail}"]
    if result.stdout != target.read_text(encoding="utf-8"):
        return [
            f"{package}: .SRCINFO is stale; regenerate it with makepkg --printsrcinfo"
        ]
    return []


def check_srcinfo(repo: Path, packages: list[str] | None = None) -> list[str]:
    selected = package_dirs(repo) if packages is None else packages
    errors = []
    with tempfile.TemporaryDirectory(prefix="check-packages-") as directory:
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

        def check(package: str) -> list[str]:
            package_dir = Path(directory) / PKGS_DIR / package
            if not package_dir.is_dir():
                return []
            return srcinfo_errors(package_dir, package)

        with ThreadPoolExecutor(max_workers=min(8, len(selected) or 1)) as executor:
            for package_errors in executor.map(check, selected):
                errors.extend(package_errors)
    return errors


def packages_from_paths(repo: Path, raw_paths: list[str]) -> list[str]:
    packages = set()
    for raw in raw_paths:
        path = Path(raw)
        if path.is_absolute():
            try:
                path = path.relative_to(repo)
            except ValueError:
                continue
        parts = path.parts
        if len(parts) >= 2 and parts[0] == PKGS_DIR:
            packages.add(parts[1])
    return sorted(packages)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--srcinfo",
        action="store_true",
        help="also verify that .SRCINFO matches PKGBUILD using the index",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="package paths to check with --srcinfo (default: all packages)",
    )
    args = parser.parse_args()

    repo = Path(__file__).resolve().parents[1]
    errors = check_repository(repo)
    if args.srcinfo:
        selected = packages_from_paths(repo, args.paths) if args.paths else None
        errors.extend(check_srcinfo(repo, selected))

    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print("All package checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
