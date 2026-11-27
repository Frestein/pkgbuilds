#!/usr/bin/env python3
"""Bump PKGBUILD versions using pkgctl version and per-package nvchecker configs."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PKGS_DIR = "pkgs"
MANUAL_PACKAGES = {"telegram-tdlib"}
PKGVER_FUNC = re.compile(r"^pkgver\(\)", re.MULTILINE)


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    stdout=None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd, check=False, cwd=cwd, text=True, capture_output=capture, stdout=stdout
    )
    if result.returncode != 0:
        if capture and result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        fail(f"{' '.join(cmd)} exited with {result.returncode}")
    return result


def configured_packages(repo: Path) -> list[Path]:
    root = repo / PKGS_DIR
    return sorted(
        path
        for path in root.iterdir()
        if path.is_dir()
        and (path / "PKGBUILD").is_file()
        and (path / ".nvchecker.toml").is_file()
    )


def is_vcs(path: Path) -> bool:
    return bool(PKGVER_FUNC.search((path / "PKGBUILD").read_text()))


def check_versions(repo: Path, paths: list[Path]) -> list[dict]:
    result = run(
        [
            "pkgctl",
            "version",
            "check",
            "--json",
            "--verbose",
            *(str(path.relative_to(repo)) for path in paths),
        ],
        cwd=repo,
        capture=True,
    )
    return json.loads(result.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show pending version bumps without editing, committing or pushing",
    )
    args = parser.parse_args()

    repo = Path(
        run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=Path(__file__).resolve().parent,
            capture=True,
        ).stdout.strip()
    )

    paths = configured_packages(repo)
    if not paths:
        print("No packages with .nvchecker.toml found.")
        return

    by_name = {path.name: path for path in paths}
    skipped: set[str] = set()
    for path in paths:
        if is_vcs(path):
            print(f"warning: {path.name}: VCS package, skipped", file=sys.stderr)
            skipped.add(path.name)
        elif path.name in MANUAL_PACKAGES:
            print(f"warning: {path.name}: bumped manually, skipped", file=sys.stderr)
            skipped.add(path.name)

    pending = [
        entry
        for entry in check_versions(repo, paths)
        if entry.get("out_of_date") and entry.get("pkgbase") not in skipped
    ]
    if not pending:
        print("No version bumps.")
        return

    for entry in pending:
        print(
            f"{entry['pkgbase']}: {entry['local_version']} -> {entry['upstream_version']}"
        )

    if args.dry_run:
        print("Dry run: no files changed, nothing committed.")
        return

    for entry in pending:
        package = entry["pkgbase"]
        path = by_name[package]
        run(["pkgctl", "version", "upgrade", str(path.relative_to(repo))], cwd=repo)
        with (path / ".SRCINFO").open("w") as srcinfo:
            run(["makepkg", "--printsrcinfo"], cwd=path, stdout=srcinfo)

        relative = path.relative_to(repo)
        run(
            [
                "git",
                "add",
                "--",
                str(relative / "PKGBUILD"),
                str(relative / ".SRCINFO"),
            ],
            cwd=repo,
        )
        subject = f"bump({package}): {entry['upstream_version']}"
        run(["git", "commit", "-m", subject], cwd=repo)

    print("\nDone. Publish with: python3 scripts/publish-aur.py")


if __name__ == "__main__":
    main()
