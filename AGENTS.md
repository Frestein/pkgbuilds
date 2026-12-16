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
- After changing `build()`, `package()`, native libraries or embedded paths,
  build the affected package and run its `check()` or a runtime smoke test;
  `prek` alone does not catch embedded build-time paths.

## Package commits

Changes under `pkgs/<pkg>/` are AUR-bound. Each commit may touch exactly one
package directory, must contain no files outside that package directory, and
must use `type(<pkg>): ...` with the exact package name as scope. Never batch
PKGBUILD edits across packages or mix them with tooling or documentation; the
`check-package-commits` commit-msg hook enforces this.

## Worktree integration

Keep `main` linear when integrating a session branch:

- Rebase the session branch onto current `main` from its worktree and rerun the
  relevant checks before integrating.
- From `main`, integrate with `git merge --ff-only <branch>`. Never use a plain
  `git merge`, `--no-ff` or a hand-written merge commit; if `--ff-only` fails,
  rebase the session branch and retry.
- Do not overwrite, stash or commit unrelated uncommitted `main` changes; report
  the conflict and ask the user.
- After a fast-forward, verify linear history and remove the merged worktree
  and branch.
