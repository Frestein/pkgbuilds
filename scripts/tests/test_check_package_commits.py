# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the package commit checker."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check-package-commits.py"
spec = importlib.util.spec_from_file_location("check_package_commits", SCRIPT)
check_package_commits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_package_commits)


class PackageCommitTests(unittest.TestCase):
    def test_non_package_commit_passes(self) -> None:
        errors = check_package_commits.check_message(
            "docs: update overview\n", ["docs/overview.org", "scripts/foo.py"]
        )
        self.assertEqual(errors, [])

    def test_single_scoped_package_commit_passes(self) -> None:
        errors = check_package_commits.check_message(
            "style(demo): format with tabs\n",
            ["pkgs/demo/PKGBUILD", "pkgs/demo/.SRCINFO"],
        )
        self.assertEqual(errors, [])

    def test_project_types_are_accepted(self) -> None:
        errors = check_package_commits.check_message(
            "bump(demo): 1.0\n", ["pkgs/demo/PKGBUILD"]
        )
        self.assertEqual(errors, [])

    def test_multiple_packages_are_rejected(self) -> None:
        errors = check_package_commits.check_message(
            "style(demo): format with tabs\n",
            ["pkgs/demo/PKGBUILD", "pkgs/other/PKGBUILD"],
        )
        self.assertTrue(any("multiple packages" in error for error in errors))

    def test_mixed_package_and_tooling_are_rejected(self) -> None:
        errors = check_package_commits.check_message(
            "style(demo): format with tabs\n",
            ["pkgs/demo/PKGBUILD", "docs/overview.org"],
        )
        self.assertTrue(any("mixes other paths" in error for error in errors))

    def test_unscoped_package_commit_is_rejected(self) -> None:
        errors = check_package_commits.check_message(
            "style: format with tabs\n", ["pkgs/demo/PKGBUILD"]
        )
        self.assertTrue(any("must use type(demo)" in error for error in errors))

    def test_wrong_scope_is_rejected(self) -> None:
        errors = check_package_commits.check_message(
            "style(other): format with tabs\n", ["pkgs/demo/PKGBUILD"]
        )
        self.assertTrue(any("does not match package" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
