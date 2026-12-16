#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish pkgbuilds package directories to their AUR repositories."""

import argparse
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PACKAGES = (
    "antifennel",
    "antifennel-git",
    "antifennel-lua54",
    "antifennel-lua55",
    "deps-fnl",
    "deps-fnl-git",
    "firefox-tridactyl-native",
    "firefox-tridactyl-native-bin",
    "lem",
    "lem-nightly",
    "lem-sdl2",
    "lem-sdl3-nightly",
    "lem-webview-nightly",
    "pam-fde-boot-pw-git",
    "rassumfrassum",
    "rassumfrassum-git",
    "tclint",
    "tclint-git",
    "telegram-tdlib",
    "tgs2png-git",
)

TEMP_ROOT = Path("/tmp/aur")
PKGS_DIR = "pkgs"
SCOPE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9._-]*)\(([^)]+)\)(!)?:\s?(.*)$")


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
        fail("working tree is not clean; commit or stash changes before publishing")


def tracked_files(repo: Path, package: str) -> set[Path]:
    """Return the package files recorded in HEAD, independent of the index."""
    prefix = f"{PKGS_DIR}/{package}"
    output = run(
        ["git", "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", f"{prefix}/"],
        cwd=repo,
        capture=True,
    ).stdout
    return {Path(name).relative_to(prefix) for name in output.split("\0") if name}


def export_committed_tree(repo: Path, package: str, destination: Path) -> None:
    """Extract the package tree from HEAD into DESTINATION."""
    tree = f"HEAD:{PKGS_DIR}/{package}"
    result = subprocess.run(
        ["git", "archive", "--format=tar", tree],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr.decode(errors="replace").rstrip(), file=sys.stderr)
        fail(f"{package}: failed to export {tree}")
    try:
        with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as archive:
            archive.extractall(destination, filter="data")
    except (OSError, tarfile.TarError) as error:
        fail(f"{package}: failed to unpack committed files: {error}")


def commit_message(repo: Path, package: str) -> tuple[str, str]:
    """Return the AUR subject and body from the last package commit."""
    log = run(
        [
            "git",
            "log",
            "--diff-filter=AMD",
            "-1",
            "--format=%B",
            "--",
            f"{PKGS_DIR}/{package}/",
        ],
        cwd=repo,
        capture=True,
    ).stdout.strip("\n")
    lines = log.splitlines()
    if not lines:
        fail(f"no commit found for {package}")

    subject = lines[0]
    body = "\n".join(lines[1:]).strip("\n")
    match = SCOPE_RE.match(subject)
    if match is None:
        fail(f"{package}: last commit is not scoped: {subject!r}")
    kind, scope, breaking, description = match.groups()
    if scope != package:
        fail(f"{package}: last commit has scope {scope!r}")
    return f"{kind}{breaking or ''}: {description}", body


def publish_package(repo: Path, package: str, dry_run: bool) -> None:
    ensure_clean_worktree(repo)
    desired = tracked_files(repo, package)
    if not desired:
        fail(f"{package}: no files committed under {PKGS_DIR}/{package}/")

    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    clone = Path(tempfile.mkdtemp(prefix=f"{package}.", dir=TEMP_ROOT))
    try:
        print(f"=== {package} ===")
        run(
            [
                "git",
                "clone",
                "--quiet",
                f"https://aur.archlinux.org/{package}.git",
                str(clone),
            ]
        )
        run(
            [
                "git",
                "remote",
                "set-url",
                "--push",
                "origin",
                f"ssh://aur@aur.archlinux.org/{package}.git",
            ],
            cwd=clone,
        )
        if run(
            ["git", "status", "--porcelain"], cwd=clone, capture=True
        ).stdout.strip():
            fail(f"{package}: AUR clone is not clean")

        head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=clone,
            text=True,
            capture_output=True,
            check=False,
        )
        base_head = head.stdout.strip() if head.returncode == 0 else None
        if base_head is None:
            print("  initial publish (empty AUR repository)")

        for tracked in run(
            ["git", "ls-files", "-z"], cwd=clone, capture=True
        ).stdout.split("\0"):
            if tracked and Path(tracked) not in desired:
                (clone / tracked).unlink(missing_ok=True)

        export_committed_tree(repo, package, clone)

        with (clone / ".SRCINFO").open("w") as srcinfo:
            run(["makepkg", "--printsrcinfo"], cwd=clone, capture=False, stdout=srcinfo)

        run(["git", "add", "-A"], cwd=clone)
        diff = subprocess.run(
            ["git", "diff", "--cached", "--quiet"], check=False, cwd=clone
        )
        if diff.returncode == 0:
            print("  no changes, skipped")
            return

        subject, body = commit_message(repo, package)

        print(f"  {subject}")
        print(
            run(
                ["git", "diff", "--cached", "--stat"], cwd=clone, capture=True
            ).stdout.rstrip()
        )

        if dry_run:
            print("  dry run: nothing committed or pushed")
            return

        remote_refs = run(
            ["git", "ls-remote", "origin", "refs/heads/master"], cwd=clone, capture=True
        ).stdout.split()
        remote_head = remote_refs[0] if remote_refs else None
        if base_head is None:
            if remote_head is not None:
                fail(f"{package}: AUR master appeared since clone, refusing to push")
        elif remote_head != base_head:
            fail(f"{package}: AUR master changed since clone, refusing to push")

        command = ["git", "commit", "-m", subject]
        if body:
            command.extend(["-m", body])
        run(command, cwd=clone)
        run(["git", "push", "--quiet", "origin", "HEAD:master"], cwd=clone)
        print("  published")
    finally:
        shutil.rmtree(clone, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be published without committing or pushing",
    )
    parser.add_argument(
        "--pkg", choices=PACKAGES, help="publish only the given package"
    )
    args = parser.parse_args()

    repo = Path(
        run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=Path(__file__).resolve().parent,
            capture=True,
        ).stdout.strip()
    )

    for package in (args.pkg,) if args.pkg else PACKAGES:
        publish_package(repo, package, args.dry_run)


if __name__ == "__main__":
    main()
