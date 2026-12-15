<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Repository conventions

`README.org` describes the project. `docs/overview.org` is the source of truth
for layout, workflows and package-specific rules; read it before working here.

Commit conventions: `docs/commit-conventions.org`.
Version bumps: `docs/bump-pkgver.org` / `scripts/bump-pkgver.py`.
Publishing: `docs/aur-publish.org` / `scripts/publish-aur.py`.
Tooling: `docs/tooling.org` / `scripts/check-packages.py`.
Formatting: `docs/formatting.org`.
Licensing: `docs/overview.org`; general Arch rules are in the `arch-packaging`
skill.

## Agent rules

- Do not commit, push or publish without an explicit request.
- Ask before destructive or history-rewriting operations.

## Package commits

Changes under `pkgs/<pkg>/` are AUR-bound. Each commit may touch exactly one
package directory, must contain no files outside that package directory, and
must use `type(<pkg>): ...` with the exact package name as scope. Never batch
PKGBUILD edits across packages or mix them with tooling or documentation; the
`check-package-commits` commit-msg hook enforces this.
