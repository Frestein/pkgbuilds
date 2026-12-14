# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the package version bump helper."""

import contextlib
import importlib.util
import io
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


class MainTests(GitRepoTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=1\n")
        self.write("pkgs/demo/.nvchecker.toml", "[demo]\n")
        self.commit_all("init(demo): 1")

    def fake_run(self, cmd, *, cwd=None, capture=False, stdout=None):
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


if __name__ == "__main__":
    unittest.main()
