# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for the package consistency checker."""

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "check-packages.py"
spec = importlib.util.spec_from_file_location("check_packages", SCRIPT)
check_packages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_packages)


class RepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory(prefix="pkgbuilds-test-")
        self.repo = Path(self._tempdir.name)

    def tearDown(self) -> None:
        self._tempdir.cleanup()

    def write(self, relative: str, content: str) -> Path:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def make_package(self, name: str = "demo") -> None:
        self.write(f"pkgs/{name}/PKGBUILD", f"pkgname={name}\n")
        self.write(f"pkgs/{name}/.SRCINFO", f"pkgbase = {name}\n")
        self.write(f"pkgs/{name}/.nvchecker.toml", f"[{name}]\n")

    def write_metadata(
        self,
        *,
        packages: tuple[str, ...] = ("demo",),
        scopes: tuple[str, ...] = ("demo", "nvchecker"),
        prek: tuple[str, ...] | None = None,
        documented: tuple[str, ...] | None = None,
    ) -> None:
        package_lines = "".join(f'    "{package}",\n' for package in packages)
        self.write("scripts/publish-aur.py", f"PACKAGES = (\n{package_lines})\n")

        scope_lines = "".join(f'  "{scope}",\n' for scope in scopes)
        self.write(
            "docs/tooling.org",
            "#+name: canonical-scopes\n"
            "#+begin_src toml :tangle no :eval never\n"
            "scopes = [\n"
            f"{scope_lines}"
            "]\n"
            "#+end_src\n",
        )

        prek_scopes = scopes if prek is None else prek
        self.write(
            "prek.toml",
            "[[repos]]\n"
            "[[repos.hooks]]\n"
            'id = "conventional-pre-commit"\n'
            f'args = ["--scopes={",".join(prek_scopes)}"]\n',
        )

        documented = packages if documented is None else documented
        documented_lines = "".join(f"- {package}\n" for package in documented)
        self.write(
            "docs/aur-publish.org",
            "* Packages\n\n"
            "Only packages maintained by Frestein are published:\n\n"
            f"{documented_lines}\n"
            "* How it works\n",
        )


class RepositoryTests(RepoTestCase):
    def test_consistent_repository_passes(self) -> None:
        self.make_package()
        self.write_metadata()

        self.assertEqual(check_packages.check_repository(self.repo), [])

    def test_missing_package_in_publish_list(self) -> None:
        self.make_package()
        self.write_metadata(packages=("other",))

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("PACKAGES" in error for error in errors))

    def test_missing_scope(self) -> None:
        self.make_package()
        self.write_metadata(scopes=("nvchecker",))

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("canonical scopes" in error for error in errors))

    def test_prek_scopes_must_match(self) -> None:
        self.make_package()
        self.write_metadata(prek=("demo",))

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("prek.toml scopes" in error for error in errors))

    def test_documented_packages_must_match(self) -> None:
        self.make_package()
        self.write_metadata(documented=("other",))

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("docs/aur-publish.org" in error for error in errors))

    def test_nvchecker_section_must_match(self) -> None:
        self.make_package()
        self.write("pkgs/demo/.nvchecker.toml", "[other]\n")
        self.write_metadata()

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("sections are other" in error for error in errors))

    def test_nvchecker_forbidden_key(self) -> None:
        self.make_package()
        self.write("pkgs/demo/.nvchecker.toml", '[demo]\ntoken = "secret"\n')
        self.write_metadata()

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("must not set token" in error for error in errors))

    def test_missing_srcinfo(self) -> None:
        self.make_package()
        (self.repo / "pkgs/demo/.SRCINFO").unlink()
        self.write_metadata()

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("missing .SRCINFO" in error for error in errors))

    def test_pkgbuild_space_indentation_is_rejected(self) -> None:
        self.make_package()
        self.write(
            "pkgs/demo/PKGBUILD",
            "pkgname=demo\nbuild() {\n  make\n}\n",
        )
        self.write_metadata()

        errors = check_packages.check_repository(self.repo)

        self.assertTrue(any("use tabs" in error for error in errors))

    def test_pkgbuild_tab_indentation_passes(self) -> None:
        self.make_package()
        self.write(
            "pkgs/demo/PKGBUILD",
            "pkgname=demo\nbuild() {\n\tmake\n}\n",
        )
        self.write_metadata()

        self.assertEqual(check_packages.check_repository(self.repo), [])


class PackagePathTests(unittest.TestCase):
    def test_packages_from_paths(self) -> None:
        repo = Path("/repo")
        paths = [
            "pkgs/demo/PKGBUILD",
            "pkgs/other/.SRCINFO",
            "docs/overview.org",
        ]

        self.assertEqual(
            check_packages.packages_from_paths(repo, paths),
            ["demo", "other"],
        )

    def test_absolute_paths_are_made_relative(self) -> None:
        repo = Path("/repo")

        self.assertEqual(
            check_packages.packages_from_paths(repo, ["/repo/pkgs/demo/PKGBUILD"]),
            ["demo"],
        )


class SrcinfoTests(unittest.TestCase):
    def test_current_srcinfo_passes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            package_dir = Path(directory)
            (package_dir / ".SRCINFO").write_text("current\n", encoding="utf-8")
            completed = subprocess.CompletedProcess([], 0, stdout="current\n")

            with mock.patch.object(
                check_packages.subprocess, "run", return_value=completed
            ):
                errors = check_packages.srcinfo_errors(package_dir, "demo")

            self.assertEqual(errors, [])

    def test_stale_srcinfo_is_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            package_dir = Path(directory)
            (package_dir / ".SRCINFO").write_text("old\n", encoding="utf-8")
            completed = subprocess.CompletedProcess([], 0, stdout="new\n")

            with mock.patch.object(
                check_packages.subprocess, "run", return_value=completed
            ):
                errors = check_packages.srcinfo_errors(package_dir, "demo")

            self.assertTrue(any("stale" in error for error in errors))

    def test_makepkg_failure_is_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pkgbuilds-test-") as directory:
            package_dir = Path(directory)
            (package_dir / ".SRCINFO").write_text("old\n", encoding="utf-8")
            completed = subprocess.CompletedProcess([], 1, stderr="boom\n")

            with mock.patch.object(
                check_packages.subprocess, "run", return_value=completed
            ):
                errors = check_packages.srcinfo_errors(package_dir, "demo")

            self.assertTrue(any("boom" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
