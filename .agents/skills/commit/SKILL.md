---
name: Commit message
description: 'Use when the user asks to write or create a commit in Russian or English ("напиши коммит", "пиши коммит", "write a commit"), or when preparing changes for a commit in this repository. Commit rules live in docs/commit-conventions.org and canonical scopes live in docs/tooling.org.'
---

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Commit message workflow

## Iron rule

Resolve the repository root with `git rev-parse --show-toplevel`. Read
`docs/commit-conventions.org` and the `canonical-scopes` block in
`docs/tooling.org` before drafting a message. They are the project-specific
source of truth; never copy conventions from another repository. Follow the
global `git-workflow` skill for general commit workflow and history rules.

## Project rules

- Use one allowed type from `docs/commit-conventions.org`, including the
  project-specific `bump` and `init` types.
- Use at most one canonical scope from `docs/tooling.org`. Do not invent scopes
  or aliases.
- Package scopes must exactly match a directory under `pkgs/`.
- AUR-bound changes touch one package per commit. Use `bump(<pkg>): <version>`
  for upgrades and `init(<pkg>): <version>` for new packages. The deprecated
  `pkg(<pkg>):` form is rejected.
- Non-package changes may omit the scope when no canonical scope fits.
- Keep the description lowercase without a trailing period. Prefer a subject
  within 50 characters; 72 is the hard limit. Wrap the body at 72 characters.
- Wrap code identifiers in backticks in the subject.
- Keep one logical change per commit. Split unrelated fixes, cleanups and
  documentation changes.

## Package commits

- Before staging, inspect paths with `git status --short`. If any path is
  under `pkgs/`, stage and commit exactly one `pkgs/<pkg>/` directory at a
  time; never include another package, tooling or documentation in the same
  commit.
- Use the exact package name as scope: `style(<pkg>): ...`, `fix(<pkg>): ...`,
  `bump(<pkg>): <version>`, `init(<pkg>): <version>`.
- Verify with `git diff --cached --name-only` that every staged path belongs
  to that package. The `check-package-commits` commit-msg hook rejects mixed,
  multi-package, unscoped or mismatched package commits.

## Adding packages

- Changes outside `pkgs/` are unscoped commits. Register a new package in
  `scripts/publish-aur.py`, `docs/tooling.org` (regenerate `prek.toml`) and
  `docs/aur-publish.org` in a separate unscoped commit.
- Add `pkgs/<pkg>/` in a scoped `init(<pkg>): <version>` commit; do not mix the
  package files with the registry commit.

## Verification

- Review `git diff --cached --stat` and `git diff --cached --check`.
- Verify the message width with
  `python3 scripts/check-commit-body.py .git/COMMIT_EDITMSG`.
- Verify the commit with `git show --stat --oneline HEAD`.

Do not commit, push or publish without an explicit user request. Follow the
global `git-workflow` skill for amend, `fixup!`, rewrite and worktree rules.
