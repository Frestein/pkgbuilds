# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the package version bump helper."""

import contextlib
import importlib.util
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "bump-pkgver.py"
spec = importlib.util.spec_from_file_location("bump_pkgver", SCRIPT)
bump_pkgver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump_pkgver)


class GitRepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._git_env = {
            key: os.environ.pop(key)
            for key in list(os.environ)
            if key.startswith("GIT_")
        }
        self._tempdir = tempfile.TemporaryDirectory(prefix="pkgbuilds-test-")
        self.root = Path(self._tempdir.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "/dev/null")

    def tearDown(self) -> None:
        self._tempdir.cleanup()
        os.environ.update(self._git_env)

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            check=True,
            text=True,
            capture_output=True,
        )

    def write(self, relative: str, content: str) -> Path:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def commit_all(self, subject: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", subject)


class CleanWorktreeTests(GitRepoTestCase):
    def test_clean_worktree_passes(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("init(demo): 1.0")

        self.assertIsNone(bump_pkgver.ensure_clean_worktree(self.repo))

    def test_modified_tracked_file_is_rejected(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("init(demo): 1.0")
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=2\n")

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            bump_pkgver.ensure_clean_worktree(self.repo)

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("working tree is not clean", stderr.getvalue())

    def test_untracked_file_is_rejected(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("init(demo): 1.0")
        self.write("pkgs/demo/notes.txt", "not committed\n")

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            bump_pkgver.ensure_clean_worktree(self.repo)

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("working tree is not clean", stderr.getvalue())


class VersionCheckTests(unittest.TestCase):
    def test_tridactyl_native_is_bumped_manually(self) -> None:
        self.assertIn("firefox-tridactyl-native-bin", bump_pkgver.MANUAL_PACKAGES)

    def test_failures_are_reported_and_abort(self) -> None:
        entries = [
            {
                "pkgbase": "demo",
                "status": "failure",
                "message": "nvchecker failed",
                "out_of_date": False,
            }
        ]

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            bump_pkgver.ensure_version_check_succeeded(entries)

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("demo: nvchecker failed", stderr.getvalue())
        self.assertIn("no packages were bumped", stderr.getvalue())

    def test_successful_check_passes(self) -> None:
        entries = [{"pkgbase": "demo", "status": "success", "out_of_date": False}]

        self.assertIsNone(bump_pkgver.ensure_version_check_succeeded(entries))

    def test_pending_bumps_filters_skipped_packages(self) -> None:
        entries = [
            {"pkgbase": "one", "out_of_date": True},
            {"pkgbase": "two", "out_of_date": True},
            {"pkgbase": "three", "out_of_date": False},
        ]

        self.assertEqual(
            bump_pkgver.pending_bumps(entries, {"two"}),
            [{"pkgbase": "one", "out_of_date": True}],
        )

    def test_unknown_pkgbase_is_reported(self) -> None:
        entries = [{"pkgbase": "missing", "out_of_date": True}]

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            bump_pkgver.ensure_known_packages(
                entries, {"demo": Path("/repo/pkgs/demo")}
            )

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("pkgbase does not match any package directory", stderr.getvalue())

    def test_known_pkgbase_passes(self) -> None:
        entries = [{"pkgbase": "demo", "out_of_date": True}]

        self.assertIsNone(
            bump_pkgver.ensure_known_packages(
                entries, {"demo": Path("/repo/pkgs/demo")}
            )
        )


class VersionStepTests(unittest.TestCase):
    def test_parse_version_candidates_filters_and_strips_prefix(self) -> None:
        config = {
            "prefix": "v",
            "include_regex": r"v[0-9.]+",
            "exclude_regex": r"v1\.9\.0",
        }
        output = (
            "a\trefs/tags/v1.8.0\n"
            "b\trefs/tags/v1.9.0\n"
            "c\trefs/tags/v2.0.0\n"
            "d\trefs/tags/not-a-version\n"
            "e\trefs/heads/main"
        )

        self.assertEqual(
            bump_pkgver.parse_version_candidates(config, output),
            [
                bump_pkgver.VersionCandidate("1.8.0", "v1.8.0"),
                bump_pkgver.VersionCandidate("2.0.0", "v2.0.0"),
            ],
        )

    def test_select_next_version_uses_version_order(self) -> None:
        candidates = [
            bump_pkgver.VersionCandidate("1.0", "v1.0"),
            bump_pkgver.VersionCandidate("1.1", "v1.1"),
            bump_pkgver.VersionCandidate("1.2", "v1.2"),
        ]
        compare = lambda left, right: (left > right) - (left < right)

        self.assertEqual(
            bump_pkgver.select_next_version(candidates, "1.0", "1.2", compare),
            bump_pkgver.VersionCandidate("1.1", "v1.1"),
        )

    def test_select_next_version_does_not_pass_latest(self) -> None:
        candidates = [
            bump_pkgver.VersionCandidate("1.0", "v1.0"),
            bump_pkgver.VersionCandidate("1.1", "v1.1"),
            bump_pkgver.VersionCandidate("1.2", "v1.2"),
        ]
        compare = lambda left, right: (left > right) - (left < right)

        self.assertEqual(
            bump_pkgver.select_next_version(candidates, "1.0", "1.1", compare),
            bump_pkgver.VersionCandidate("1.1", "v1.1"),
        )

    def test_select_next_version_returns_none_when_current_is_latest(self) -> None:
        candidates = [bump_pkgver.VersionCandidate("1.0", "v1.0")]
        compare = lambda left, right: (left > right) - (left < right)

        self.assertIsNone(
            bump_pkgver.select_next_version(candidates, "1.0", "1.0", compare)
        )


class PkgbuildVersionTests(unittest.TestCase):
    def test_set_pkgbuild_version_updates_pkgver_and_resets_pkgrel(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            (path / "PKGBUILD").write_text("pkgver=1.0\npkgrel=2\n", encoding="utf-8")

            bump_pkgver.set_pkgbuild_version(path, "1.1")

            self.assertEqual(
                (path / "PKGBUILD").read_text(encoding="utf-8"),
                "pkgver=1.1\npkgrel=1\n",
            )

    def test_set_pkgbuild_version_prefers_srcver(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            (path / "PKGBUILD").write_text(
                "_srcver=1.0-1\npkgver=${_srcver//-/_}\npkgrel=2\n",
                encoding="utf-8",
            )

            bump_pkgver.set_pkgbuild_version(path, "1.0-2")

            self.assertEqual(
                (path / "PKGBUILD").read_text(encoding="utf-8"),
                "_srcver=1.0-2\npkgver=${_srcver//-/_}\npkgrel=1\n",
            )


class SrcinfoTests(unittest.TestCase):
    def test_regenerate_srcinfo_replaces_content_and_preserves_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            target = path / ".SRCINFO"
            target.write_text("old\n", encoding="utf-8")
            target.chmod(0o640)
            completed = subprocess.CompletedProcess([], 0, stdout="new\n")

            with mock.patch.object(
                bump_pkgver, "run", return_value=completed
            ) as run_mock:
                bump_pkgver.regenerate_srcinfo(path)

            self.assertEqual(target.read_text(encoding="utf-8"), "new\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
            self.assertEqual(sorted(item.name for item in path.iterdir()), [".SRCINFO"])
            run_mock.assert_called_once_with(
                ["makepkg", "--printsrcinfo"], cwd=path, capture=True
            )

    def test_regenerate_srcinfo_keeps_old_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            target = path / ".SRCINFO"
            target.write_text("old\n", encoding="utf-8")

            with (
                mock.patch.object(bump_pkgver, "run", side_effect=SystemExit(1)),
                self.assertRaises(SystemExit),
            ):
                bump_pkgver.regenerate_srcinfo(path)

            self.assertEqual(target.read_text(encoding="utf-8"), "old\n")
            self.assertEqual(sorted(item.name for item in path.iterdir()), [".SRCINFO"])

    def test_regenerate_srcinfo_rejects_empty_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            target = path / ".SRCINFO"
            target.write_text("old\n", encoding="utf-8")
            completed = subprocess.CompletedProcess([], 0, stdout="  \n")

            with (
                mock.patch.object(bump_pkgver, "run", return_value=completed),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                bump_pkgver.regenerate_srcinfo(path)

            self.assertEqual(target.read_text(encoding="utf-8"), "old\n")


class CommitBumpTests(GitRepoTestCase):
    def test_commit_contains_only_package_files(self) -> None:
        package = self.repo / "pkgs" / "demo"
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=1\n")
        self.write("pkgs/demo/.SRCINFO", "pkgver=1\n")
        self.write("unrelated.txt", "initial\n")
        self.commit_all("init(demo): 1")

        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=2\n")
        self.write("pkgs/demo/.SRCINFO", "pkgver=2\n")
        self.write("unrelated.txt", "staged but unrelated\n")
        self.git("add", "-A")

        with contextlib.redirect_stdout(io.StringIO()):
            bump_pkgver.commit_bump(self.repo, package, "bump(demo): 2")

        committed = self.git("show", "--pretty=", "--name-only", "HEAD").stdout.split()
        self.assertEqual(
            sorted(committed),
            ["pkgs/demo/.SRCINFO", "pkgs/demo/PKGBUILD"],
        )
        staged = self.git("diff", "--cached", "--name-only").stdout.split()
        self.assertEqual(staged, ["unrelated.txt"])


class ChecksumTests(unittest.TestCase):
    def test_update_checksums_restores_tab_formatting(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            path = Path(directory)
            completed = subprocess.CompletedProcess([], 0)

            with mock.patch.object(
                bump_pkgver, "run", return_value=completed
            ) as run_mock:
                bump_pkgver.update_checksums(path)

            commands = [call.args[0] for call in run_mock.call_args_list]
            self.assertEqual(
                commands,
                [["updpkgsums"], ["shfmt", "-w", "PKGBUILD"]],
            )
            self.assertEqual(run_mock.call_args_list[1].kwargs, {"cwd": path})


class FirefoxNativeTests(unittest.TestCase):
    def test_invalid_native_version_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            package = Path(directory)
            (package / "PKGBUILD").write_text(
                "pkgname=firefox-tridactyl-native\n"
                "pkgver=1\n"
                "_nativever=0.1\n"
                "pkgrel=1\n",
                encoding="utf-8",
            )
            (package / "check-native-version").write_text(
                "#!/bin/sh\nprintf 'not a version\\n'\n",
                encoding="utf-8",
            )
            with (
                contextlib.redirect_stderr(io.StringIO()) as stderr,
                self.assertRaises(SystemExit) as raised,
            ):
                bump_pkgver.update_firefox_native(
                    package, bump_pkgver.VersionCandidate("2", "v2")
                )

            self.assertEqual(raised.exception.code, 1)
            self.assertIn("invalid native host version", stderr.getvalue())


class MainTests(GitRepoTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=1\n")
        self.write("pkgs/demo/.nvchecker.toml", "[demo]\n")
        self.commit_all("init(demo): 1")

    def fake_run(self, cmd, *, cwd=None, capture=False, stdout=None, env=None):
        if cmd[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{self.repo}\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="")

    def test_check_failure_aborts_before_any_upgrade(self) -> None:
        entries = [
            {
                "pkgbase": "demo",
                "status": "failure",
                "message": "nvchecker failed",
                "out_of_date": False,
            }
        ]

        with (
            mock.patch.object(
                bump_pkgver, "run", side_effect=self.fake_run
            ) as run_mock,
            mock.patch.object(bump_pkgver, "check_versions", return_value=entries),
            mock.patch.object(sys, "argv", ["bump-pkgver.py"]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            bump_pkgver.main()

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertFalse(
            any(command[:3] == ["pkgctl", "version", "upgrade"] for command in commands)
        )

    def test_dry_run_does_not_upgrade_or_commit(self) -> None:
        entries = [
            {
                "pkgbase": "demo",
                "status": "success",
                "out_of_date": True,
                "local_version": "1",
                "upstream_version": "2",
            }
        ]

        with (
            mock.patch.object(
                bump_pkgver, "run", side_effect=self.fake_run
            ) as run_mock,
            mock.patch.object(bump_pkgver, "check_versions", return_value=entries),
            mock.patch.object(sys, "argv", ["bump-pkgver.py", "--dry-run"]),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            bump_pkgver.main()

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertFalse(
            any(command[:3] == ["pkgctl", "version", "upgrade"] for command in commands)
        )
        self.assertFalse(any(command[:2] == ["git", "commit"] for command in commands))
        self.assertIn("demo: 1 -> 2", stdout.getvalue())
        self.assertIn("Dry run", stdout.getvalue())

    def test_step_dry_run_uses_next_version(self) -> None:
        entries = [
            {
                "pkgbase": "demo",
                "status": "success",
                "out_of_date": True,
                "local_version": "1",
                "upstream_version": "3",
            }
        ]
        candidate = bump_pkgver.VersionCandidate("2", "v2")

        with (
            mock.patch.object(
                bump_pkgver, "run", side_effect=self.fake_run
            ) as run_mock,
            mock.patch.object(bump_pkgver, "check_versions", return_value=entries),
            mock.patch.object(bump_pkgver, "next_step_version", return_value=candidate),
            mock.patch.object(sys, "argv", ["bump-pkgver.py", "--step", "--dry-run"]),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            bump_pkgver.main()

        commands = [call.args[0] for call in run_mock.call_args_list]
        self.assertFalse(
            any(command[:3] == ["pkgctl", "version", "upgrade"] for command in commands)
        )
        self.assertFalse(any(command[:2] == ["git", "commit"] for command in commands))
        self.assertIn("demo: 1 -> 2", stdout.getvalue())
        self.assertIn("Dry run", stdout.getvalue())

    def test_step_updates_and_commits_next_version(self) -> None:
        entries = [
            {
                "pkgbase": "demo",
                "status": "success",
                "out_of_date": True,
                "local_version": "1",
                "upstream_version": "3",
            }
        ]
        candidate = bump_pkgver.VersionCandidate("2", "v2")
        package = self.repo / "pkgs" / "demo"

        with (
            mock.patch.object(bump_pkgver, "run", side_effect=self.fake_run),
            mock.patch.object(bump_pkgver, "check_versions", return_value=entries),
            mock.patch.object(bump_pkgver, "next_step_version", return_value=candidate),
            mock.patch.object(bump_pkgver, "update_package_version") as update_mock,
            mock.patch.object(bump_pkgver, "regenerate_srcinfo") as srcinfo_mock,
            mock.patch.object(bump_pkgver, "commit_bump") as commit_mock,
            mock.patch.object(sys, "argv", ["bump-pkgver.py", "--step"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            bump_pkgver.main()

        update_mock.assert_called_once_with(package, candidate)
        srcinfo_mock.assert_called_once_with(package)
        commit_mock.assert_called_once_with(self.repo, package, "bump(demo): 2")


if __name__ == "__main__":
    unittest.main()
