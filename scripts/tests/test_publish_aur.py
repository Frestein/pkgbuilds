# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the AUR publisher."""

import contextlib
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "publish-aur.py"
spec = importlib.util.spec_from_file_location("publish_aur", SCRIPT)
publish_aur = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish_aur)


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

    def write(self, relative: str, content: str, *, mode: int | None = None) -> Path:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if mode is not None:
            path.chmod(mode)
        return path

    def commit_all(self, subject: str, body: str | None = None) -> None:
        self.git("add", "-A")
        command = ["commit", "-q", "--no-verify", "-m", subject]
        if body is not None:
            command.extend(["-m", body])
        self.git(*command)


class CleanWorktreeTests(GitRepoTestCase):
    def test_clean_worktree_passes(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("init(demo): 1.0")

        self.assertIsNone(publish_aur.ensure_clean_worktree(self.repo))

    def test_modified_tracked_file_is_rejected(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("init(demo): 1.0")
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\npkgver=2\n")

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            publish_aur.ensure_clean_worktree(self.repo)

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
            publish_aur.ensure_clean_worktree(self.repo)

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("working tree is not clean", stderr.getvalue())


class CommittedTreeTests(GitRepoTestCase):
    def test_tracked_files_come_from_head_not_the_index(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "committed\n")
        self.commit_all("init(demo): 1.0")
        self.write("pkgs/demo/PKGBUILD", "staged\n")
        self.write("pkgs/demo/staged.txt", "staged\n")
        self.git("add", "-A")

        self.assertEqual(
            publish_aur.tracked_files(self.repo, "demo"),
            {Path("PKGBUILD")},
        )

    def test_export_uses_head_content_and_preserves_mode(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "committed\n", mode=0o755)
        self.commit_all("init(demo): 1.0")
        self.write("pkgs/demo/PKGBUILD", "worktree\n")
        destination = self.root / "export"
        destination.mkdir()

        publish_aur.export_committed_tree(self.repo, "demo", destination)

        exported = destination / "PKGBUILD"
        self.assertEqual(exported.read_text(encoding="utf-8"), "committed\n")
        self.assertTrue(exported.stat().st_mode & 0o100)

    def test_tracked_files_handles_spaces(self) -> None:
        self.write("pkgs/demo/dir with spaces/file name.txt", "content\n")
        self.commit_all("init(demo): 1.0")

        self.assertEqual(
            publish_aur.tracked_files(self.repo, "demo"),
            {Path("dir with spaces/file name.txt")},
        )


class CommitMessageTests(GitRepoTestCase):
    def test_strips_scope_and_preserves_body(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all(
            "fix(demo): adjust build",
            "First paragraph.\n\nSecond paragraph.",
        )

        self.assertEqual(
            publish_aur.commit_message(self.repo, "demo"),
            ("fix: adjust build", "First paragraph.\n\nSecond paragraph."),
        )

    def test_breaking_change_marker_is_preserved(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("fix(demo)!: drop legacy")

        self.assertEqual(
            publish_aur.commit_message(self.repo, "demo"),
            ("fix!: drop legacy", ""),
        )

    def test_unscoped_commit_is_rejected(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("refactor: move packages")

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            publish_aur.commit_message(self.repo, "demo")

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("not scoped", stderr.getvalue())

    def test_wrong_scope_is_rejected(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.commit_all("fix(other): adjust build")

        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            publish_aur.commit_message(self.repo, "demo")

        self.assertEqual(raised.exception.code, 1)
        self.assertIn("scope 'other'", stderr.getvalue())

    def test_deletion_only_commit_is_used(self) -> None:
        self.write("pkgs/demo/PKGBUILD", "pkgname=demo\n")
        self.write("pkgs/demo/obsolete.install", "obsolete\n")
        self.commit_all("init(demo): 1.0")
        (self.repo / "pkgs/demo/obsolete.install").unlink()
        self.commit_all("fix(demo): remove obsolete install script")

        self.assertEqual(
            publish_aur.commit_message(self.repo, "demo"),
            ("fix: remove obsolete install script", ""),
        )


class PublishDryRunTests(GitRepoTestCase):
    def test_dry_run_never_commits_or_pushes(self) -> None:
        clone = self.root / "clone"
        clone.mkdir()
        aur_root = self.root / "aur"

        def fake_run(cmd, *, cwd=None, capture=False, stdout=None):
            return subprocess.CompletedProcess(cmd, 0, stdout="")

        with (
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch.object(publish_aur, "TEMP_ROOT", aur_root),
            mock.patch.object(publish_aur, "ensure_clean_worktree") as ensure_clean,
            mock.patch.object(
                publish_aur, "tracked_files", return_value={Path("PKGBUILD")}
            ),
            mock.patch.object(publish_aur, "export_committed_tree") as export_tree,
            mock.patch.object(
                publish_aur, "commit_message", return_value=("fix: test", "")
            ),
            mock.patch.object(publish_aur.tempfile, "mkdtemp", return_value=str(clone)),
            mock.patch.object(publish_aur, "run", side_effect=fake_run) as run_mock,
            mock.patch.object(publish_aur.subprocess, "run") as subprocess_run,
        ):
            subprocess_run.return_value = subprocess.CompletedProcess([], 1)
            publish_aur.publish_package(self.repo, "demo", dry_run=True)

        commands = [call.args[0] for call in run_mock.call_args_list]
        commands += [call.args[0] for call in subprocess_run.call_args_list]
        self.assertFalse(any(command[:2] == ["git", "commit"] for command in commands))
        self.assertFalse(any(command[:2] == ["git", "push"] for command in commands))
        ensure_clean.assert_called_once_with(self.repo)
        export_tree.assert_called_once_with(self.repo, "demo", clone)


if __name__ == "__main__":
    unittest.main()
