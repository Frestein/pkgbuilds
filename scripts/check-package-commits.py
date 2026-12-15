#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reject commits that mix packages or mismatch package commit scopes."""

import re
import subprocess
import sys
from pathlib import Path

PKGS_DIR = "pkgs"
SUBJECT_SCOPE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*\(([^)]+)\)(?:!)?:")


def staged_paths() -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    return [path for path in result.stdout.split("\0") if path]


def check_message(message: str, paths: list[str]) -> list[str]:
    packages = sorted(
        {
            parts[1]
            for path in paths
            if len(parts := Path(path).parts) >= 3 and parts[0] == PKGS_DIR
        }
    )
    if not packages:
        return []
    errors = []
    if len(packages) > 1:
        errors.append("commit touches multiple packages: " + ", ".join(packages))
        return errors

    package = packages[0]
    outside = sorted(
        path for path in paths if not path.startswith(f"{PKGS_DIR}/{package}/")
    )
    if outside:
        errors.append(
            f"package commit for {package} mixes other paths: " + ", ".join(outside)
        )

    lines = message.splitlines()
    subject = lines[0] if lines else ""
    match = SUBJECT_SCOPE.match(subject)
    if match is None:
        errors.append(f"package commit must use type({package}): ...: {subject!r}")
    elif match.group(1) != package:
        errors.append(f"scope {match.group(1)!r} does not match package {package!r}")
    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "usage: check-package-commits.py <commit-message-file>",
            file=sys.stderr,
        )
        return 2
    message = Path(sys.argv[1]).read_text(encoding="utf-8")
    errors = check_message(message, staged_paths())
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
