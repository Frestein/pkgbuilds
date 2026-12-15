#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bump PKGBUILD versions using pkgctl version and per-package nvchecker configs.

With --step, advance each package by at most one upstream version per run.
"""

import argparse
import functools
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib

PKGS_DIR = "pkgs"
MANUAL_PACKAGES = {
    "telegram-tdlib",
    "firefox-tridactyl-native",
    "firefox-tridactyl-native-bin",
}
STEP_HANDLERS = {
    "telegram-tdlib",
    "firefox-tridactyl-native",
    "firefox-tridactyl-native-bin",
}
STEP_CONFIG_KEYS = {
    "source",
    "git",
    "github",
    "use_max_tag",
    "use_latest_tag",
    "prefix",
    "include_regex",
    "exclude_regex",
}
PKGVER_FUNC = re.compile(r"^pkgver\(\)", re.MULTILINE)


@dataclass(frozen=True)
class VersionCandidate:
    version: str
    tag: str


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    stdout=None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        check=False,
        cwd=cwd,
        text=True,
        capture_output=capture,
        stdout=stdout,
        env=env,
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


def load_nvchecker_config(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as error:
        fail(f"{path}: failed to read nvchecker config: {error}")


def package_nvchecker_config(path: Path) -> dict | None:
    """Return the nvchecker section for a package, if it is unambiguous."""
    config = load_nvchecker_config(path / ".nvchecker.toml")
    section = config.get(path.name)
    if isinstance(section, dict):
        return section
    sections = [
        value
        for key, value in config.items()
        if key != "__config__" and isinstance(value, dict)
    ]
    if len(sections) == 1:
        return sections[0]
    return None


def version_repo_url(config: dict) -> str | None:
    """Return a git URL for nvchecker sources that expose tags."""
    source = config.get("source")
    if source == "git":
        url = config.get("git")
    elif source == "github":
        repo = config.get("github")
        url = f"https://github.com/{repo}.git" if isinstance(repo, str) else None
    else:
        return None
    return url if isinstance(url, str) and url else None


def parse_version_candidates(config: dict, output: str) -> list[VersionCandidate]:
    """Parse `git ls-remote --tags --refs` output into version candidates."""
    prefix = config.get("prefix") or ""
    include = config.get("include_regex")
    exclude = config.get("exclude_regex")
    candidates = []
    seen = set()

    for line in output.splitlines():
        if "\t" not in line:
            continue
        _, ref = line.split("\t", 1)
        if not ref.startswith("refs/tags/"):
            continue
        tag = ref.removeprefix("refs/tags/")
        if include and re.fullmatch(include, tag) is None:
            continue
        if exclude and re.fullmatch(exclude, tag):
            continue
        version = tag[len(prefix) :] if prefix and tag.startswith(prefix) else tag
        if not version or version in seen:
            continue
        seen.add(version)
        candidates.append(VersionCandidate(version=version, tag=tag))

    return candidates


def list_version_candidates(config: dict) -> list[VersionCandidate]:
    url = version_repo_url(config)
    if url is None:
        return []
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    result = run(["git", "ls-remote", "--tags", "--refs", url], capture=True, env=env)
    return parse_version_candidates(config, result.stdout)


def compare_versions(left: str, right: str) -> int:
    result = run(["vercmp", left, right], capture=True)
    try:
        return int(result.stdout.strip())
    except ValueError:
        fail(f"vercmp returned an invalid result for {left!r} and {right!r}")


def select_next_version(
    candidates: list[VersionCandidate],
    current: str,
    latest: str,
    compare=compare_versions,
) -> VersionCandidate | None:
    """Return the lowest candidate newer than current and at most latest."""
    eligible = [
        candidate
        for candidate in candidates
        if compare(current, candidate.version) < 0
        and compare(candidate.version, latest) <= 0
    ]
    if not eligible:
        return None
    return min(
        eligible,
        key=functools.cmp_to_key(
            lambda left, right: compare(left.version, right.version)
        ),
    )


def next_step_version(path: Path, entry: dict) -> VersionCandidate | None:
    """Find the next upstream version for a package, if it is supported."""
    config = package_nvchecker_config(path)
    if config is None or not set(config).issubset(STEP_CONFIG_KEYS):
        return None
    current = entry.get("local_version")
    latest = entry.get("upstream_version")
    if not current or not latest:
        return None
    candidates = list_version_candidates(config)
    return select_next_version(candidates, str(current), str(latest))


def set_pkgbuild_version(path: Path, version: str) -> None:
    """Set pkgver (or _srcver) and reset pkgrel in a PKGBUILD."""
    pkgbuild = path / "PKGBUILD"
    text = pkgbuild.read_text(encoding="utf-8")
    if re.search(r"^_srcver=", text, re.MULTILINE):
        pattern, replacement = r"^_srcver=.*$", f"_srcver={version}"
    else:
        if re.fullmatch(r"[A-Za-z0-9._+~]+", version) is None:
            fail(f"{path.name}: invalid pkgver {version!r}")
        pattern, replacement = r"^pkgver=.*$", f"pkgver={version}"

    text, count = re.subn(
        pattern, lambda _: replacement, text, count=1, flags=re.MULTILINE
    )
    if count != 1:
        fail(f"{path.name}: could not update version in PKGBUILD")
    text, count = re.subn(r"^pkgrel=.*$", "pkgrel=1", text, count=1, flags=re.MULTILINE)
    if count != 1:
        fail(f"{path.name}: could not reset pkgrel in PKGBUILD")
    pkgbuild.write_text(text, encoding="utf-8")


def update_checksums(path: Path) -> None:
    """Refresh checksums and restore the PKGBUILD tab indentation."""
    with tempfile.TemporaryDirectory(prefix="pkgbuilds-src-") as srcdest:
        env = os.environ.copy()
        env["SRCDEST"] = srcdest
        run(["updpkgsums"], cwd=path, env=env)
    run(["shfmt", "-w", "PKGBUILD"], cwd=path)


def resolve_tag_commit(url: str, tag: str) -> str:
    """Resolve a tag to a commit, preferring the peeled commit for annotations."""
    result = run(
        [
            "git",
            "ls-remote",
            "--tags",
            url,
            f"refs/tags/{tag}",
            f"refs/tags/{tag}^{{}}",
        ],
        capture=True,
    )
    fallback = None
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        revision, ref = line.split("\t", 1)
        if ref == f"refs/tags/{tag}^{{}}":
            return revision
        if ref == f"refs/tags/{tag}":
            fallback = revision
    if fallback is None:
        fail(f"could not resolve tag {tag} in {url}")
    return fallback


def verify_commit(url: str, revision: str) -> None:
    """Ensure a commit is available from the upstream source repository."""
    with tempfile.TemporaryDirectory(prefix="pkgbuilds-git-") as directory:
        run(["git", "init", "--bare", "--quiet", directory])
        run(
            [
                "git",
                f"--git-dir={directory}",
                "fetch",
                "--quiet",
                "--depth=1",
                url,
                revision,
            ]
        )


def update_telegram_tdlib(path: Path, candidate: VersionCandidate) -> None:
    config = package_nvchecker_config(path)
    mirror = version_repo_url(config) if config is not None else None
    if mirror is None:
        fail(f"{path.name}: no mirror repository configured")
    revision = resolve_tag_commit(mirror, candidate.tag)
    verify_commit("https://github.com/tdlib/td.git", revision)

    pkgbuild = path / "PKGBUILD"
    text = pkgbuild.read_text(encoding="utf-8")
    text, count = re.subn(
        r"(#commit=)[0-9a-f]{40}",
        lambda match: match.group(1) + revision,
        text,
        count=1,
    )
    if count != 1:
        fail(f"{path.name}: could not update the pinned commit")
    pkgbuild.write_text(text, encoding="utf-8")
    set_pkgbuild_version(path, candidate.version)


def update_firefox_native(path: Path, candidate: VersionCandidate) -> None:
    script = path / "check-native-version"
    if not script.is_file():
        fail(f"{path.name}: check-native-version is missing")
    result = run(["sh", str(script), candidate.tag], cwd=path, capture=True)
    native_version = result.stdout.strip()
    if not native_version:
        fail(f"{path.name}: could not determine the native host version")
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", native_version) is None:
        fail(f"{path.name}: invalid native host version {native_version!r}")

    pkgbuild = path / "PKGBUILD"
    text = pkgbuild.read_text(encoding="utf-8")
    text, count = re.subn(
        r"^_nativever=.*$",
        lambda _: f"_nativever={native_version}",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        fail(f"{path.name}: could not update _nativever")
    pkgbuild.write_text(text, encoding="utf-8")
    set_pkgbuild_version(path, candidate.version)


def update_package_version(path: Path, candidate: VersionCandidate) -> None:
    """Update a package to a specific upstream version and refresh checksums."""
    if path.name == "telegram-tdlib":
        update_telegram_tdlib(path, candidate)
    elif path.name in {"firefox-tridactyl-native", "firefox-tridactyl-native-bin"}:
        update_firefox_native(path, candidate)
    else:
        text = (path / "PKGBUILD").read_text(encoding="utf-8")
        if re.search(r"\$\{?(?:pkgver|_srcver)\}?", text) is None:
            fail(f"{path.name}: PKGBUILD does not reference pkgver")
        set_pkgbuild_version(path, candidate.version)
    update_checksums(path)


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
    parser.add_argument(
        "--step",
        action="store_true",
        help="advance each package by at most one upstream version",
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
        elif path.name in MANUAL_PACKAGES and not (
            args.step and path.name in STEP_HANDLERS
        ):
            print(f"warning: {path.name}: bumped manually, skipped", file=sys.stderr)
            skipped.add(path.name)

    entries = check_versions(repo, paths)
    ensure_version_check_succeeded(entries)
    pending = pending_bumps(entries, skipped)
    if not pending:
        print("No version bumps.")
        return

    ensure_known_packages(pending, by_name)
    targets: dict[str, VersionCandidate | None] = {}
    for entry in pending:
        package = entry["pkgbase"]
        target = str(entry["upstream_version"])
        candidate = None
        if args.step:
            candidate = next_step_version(by_name[package], entry)
            if candidate is None:
                print(
                    f"warning: {package}: cannot determine next version; skipped",
                    file=sys.stderr,
                )
                continue
            target = candidate.version
        targets[package] = candidate
        print(f"{package}: {entry['local_version']} -> {target}")

    if not targets:
        print("No version bumps.")
        return

    if args.dry_run:
        print("Dry run: no files changed, nothing committed.")
        return

    for entry in pending:
        package = entry["pkgbase"]
        if package not in targets:
            continue
        path = by_name[package]
        candidate = targets[package]
        if args.step:
            if candidate is None:
                continue
            update_package_version(path, candidate)
        else:
            run(["pkgctl", "version", "upgrade", str(path.relative_to(repo))], cwd=repo)
        regenerate_srcinfo(path)
        subject = f"bump({package}): {candidate.version if candidate else entry['upstream_version']}"
        commit_bump(repo, path, subject)

    print("\nDone. Publish with: python3 scripts/publish-aur.py")


if __name__ == "__main__":
    main()
