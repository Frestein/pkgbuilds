# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the package license checker."""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "check-licenses.py"
spec = importlib.util.spec_from_file_location("check_licenses", SCRIPT)
check_licenses = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_licenses)

REUSE_TOML = """\
version = 1

[[annotations]]
path = [
    "PKGBUILD",
    ".SRCINFO",
]
SPDX-FileCopyrightText = "Test"
SPDX-License-Identifier = "0BSD"
"""


class LicenseCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="pkgbuilds-test-")
        self.root = Path(self.tempdir.name)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def make_package(self, name: str = "demo") -> Path:
        package = self.root / "pkgs" / name
        package.mkdir(parents=True)
        (package / "PKGBUILD").write_text(f"pkgname={name}\n", encoding="utf-8")
        (package / ".SRCINFO").write_text(f"pkgbase = {name}\n", encoding="utf-8")
        (package / "LICENSE").write_text("0BSD text\n", encoding="utf-8")
        (package / "REUSE.toml").write_text(REUSE_TOML, encoding="utf-8")
        (package / "LICENSES").mkdir()
        os.symlink(
            "../LICENSE",
            package / "LICENSES" / "0BSD.txt",
        )
        return package

    def test_valid_layout_passes(self) -> None:
        package = self.make_package()

        self.assertEqual(check_licenses.layout_errors(package, "demo"), [])

    def test_missing_license_is_reported(self) -> None:
        package = self.make_package()
        (package / "LICENSE").unlink()

        errors = check_licenses.layout_errors(package, "demo")

        self.assertTrue(any("missing LICENSE" in error for error in errors))

    def test_missing_reuse_toml_is_reported(self) -> None:
        package = self.make_package()
        (package / "REUSE.toml").unlink()

        errors = check_licenses.layout_errors(package, "demo")

        self.assertTrue(any("missing REUSE.toml" in error for error in errors))

    def test_symlink_is_required(self) -> None:
        package = self.make_package()
        link = package / "LICENSES" / "0BSD.txt"
        link.unlink()
        link.write_text("../LICENSE\n", encoding="utf-8")

        errors = check_licenses.layout_errors(package, "demo")

        self.assertTrue(any("must be a symlink" in error for error in errors))

    def test_wrong_symlink_target_is_reported(self) -> None:
        package = self.make_package()
        link = package / "LICENSES" / "0BSD.txt"
        link.unlink()
        os.symlink("../OTHER", link)

        errors = check_licenses.layout_errors(package, "demo")

        self.assertTrue(any("points to '../OTHER'" in error for error in errors))

    def test_adopted_packages_without_metadata_are_skipped(self) -> None:
        self.make_package("authored")
        adopted = self.root / "pkgs" / "adopted"
        adopted.mkdir(parents=True)
        (adopted / "PKGBUILD").write_text("pkgname=adopted\n", encoding="utf-8")

        self.assertEqual(check_licenses.authored_packages(self.root), ["authored"])

    def test_check_repository_uses_packages_from_index(self) -> None:
        saved_env = {
            key: os.environ.pop(key)
            for key in list(os.environ)
            if key.startswith("GIT_")
        }
        try:
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
            self.make_package("tracked")
            subprocess.run(["git", "add", "pkgs/tracked"], cwd=self.root, check=True)
            self.make_package("untracked")

            with mock.patch.object(check_licenses, "check_package", return_value=[]):
                self.assertEqual(check_licenses.check_repository(self.root), [])
        finally:
            os.environ.update(saved_env)

    @unittest.skipUnless(shutil.which("reuse"), "reuse is not installed")
    def test_reuse_lint_passes_on_isolated_package(self) -> None:
        package = self.make_package()

        self.assertEqual(check_licenses.reuse_errors(package, "demo"), [])

    @unittest.skipUnless(shutil.which("reuse"), "reuse is not installed")
    def test_unannotated_file_fails_reuse_lint(self) -> None:
        package = self.make_package()
        (package / "extra.txt").write_text("extra\n", encoding="utf-8")

        errors = check_licenses.reuse_errors(package, "demo")

        self.assertTrue(any("reuse lint failed" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
