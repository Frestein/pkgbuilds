#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bump PKGBUILD versions using pkgctl version and per-package nvchecker configs."""

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

PKGS_DIR = "pkgs"
MANUAL_PACKAGES = {
    "telegram-tdlib",
    "firefox-tridactyl-native",
    "firefox-tridactyl-native-bin",
}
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


def ensure_clean_worktree(repo: Path) -> None:
    """Abort when the source repository has uncommitted or untracked files."""
    status = run(
        ["git", "status", "--porcelain", "--untracked-files=normal"],
        cwd=repo,
        capture=True,
    ).stdout.rstrip()
    if status:
        print(status, file=sys.stderr)
        fail("working tree is not clean; commit or stash changes before bumping")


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


def ensure_version_check_succeeded(entries: list[dict]) -> None:
    """Abort before any changes when nvchecker reported failures."""
    failures = [entry for entry in entries if entry.get("status") == "failure"]
    if not failures:
        return
    for entry in failures:
        package = entry.get("pkgbase") or "<unknown>"
        message = entry.get("message") or "version check failed"
        print(f"error: {package}: {message}", file=sys.stderr)
    fail("version check failed; no packages were bumped")


def pending_bumps(entries: list[dict], skipped: set[str]) -> list[dict]:
    """Return out-of-date entries that are not handled manually."""
    return [
        entry
        for entry in entries
        if entry.get("out_of_date") and entry.get("pkgbase") not in skipped
    ]


def ensure_known_packages(entries: list[dict], by_name: dict[str, Path]) -> None:
    """Abort when a pkgbase cannot be mapped to a package directory."""
    unknown = sorted(
        {
            str(entry.get("pkgbase") or "<unknown>")
            for entry in entries
            if entry.get("pkgbase") not in by_name
        }
    )
    if not unknown:
        return
    for package in unknown:
        print(
            f"error: {package}: pkgbase does not match any package directory",
            file=sys.stderr,
        )
    fail("cannot map pkgbase to package directories")


def regenerate_srcinfo(path: Path) -> None:
    """Regenerate .SRCINFO atomically, preserving the existing file mode."""
    result = run(["makepkg", "--printsrcinfo"], cwd=path, capture=True)
    content = result.stdout
    if not content.strip():
        fail(f"{path.name}: makepkg produced empty .SRCINFO")

    target = path / ".SRCINFO"
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
    descriptor, temporary = tempfile.mkstemp(dir=path, prefix=".SRCINFO.", text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except OSError as error:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        fail(f"{path.name}: failed to write .SRCINFO: {error}")


def commit_bump(repo: Path, path: Path, subject: str) -> None:
    """Stage and commit only the bumped PKGBUILD and .SRCINFO."""
    relative = path.relative_to(repo)
    files = [str(relative / "PKGBUILD"), str(relative / ".SRCINFO")]
    run(["git", "add", "--", *files], cwd=repo)
    run(["git", "commit", "-m", subject, "--", *files], cwd=repo)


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
    ensure_clean_worktree(repo)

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

    entries = check_versions(repo, paths)
    ensure_version_check_succeeded(entries)
    pending = pending_bumps(entries, skipped)
    if not pending:
        print("No version bumps.")
        return

    ensure_known_packages(pending, by_name)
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
        regenerate_srcinfo(path)
        subject = f"bump({package}): {entry['upstream_version']}"
        commit_bump(repo, path, subject)

    print("\nDone. Publish with: python3 scripts/publish-aur.py")


if __name__ == "__main__":
    main()
