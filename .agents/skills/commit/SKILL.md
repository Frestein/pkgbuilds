---
name: Commit message
description: Use when drafting or creating commits in this repository. Commit rules live in docs/commit-conventions.org and canonical scopes live in docs/tooling.org.
---

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Commit message workflow

## Source of truth

Resolve the repository root with `git rev-parse --show-toplevel`. Read
`docs/commit-conventions.org` and the `canonical-scopes` block in
`docs/tooling.org` before drafting a message. Never copy conventions from
another repository.

## Draft

- Use one type and at most one canonical scope. Do not invent aliases.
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

## Workflow

1. Run `git status --short` and inspect `git diff` before staging.
2. Stage only the intended files; never use `git add -A` blindly.
3. Review `git diff --cached --stat` and `git diff --cached --check`.
4. Create the commit with explicit subject and body arguments.
5. Verify with `git show --stat --oneline HEAD` and run
   `python3 scripts/check-commit-body.py .git/COMMIT_EDITMSG`.

Do not commit, push or publish without an explicit user request. Never
force-push. Amending requires the same publication checks as in the global
agent instructions.
