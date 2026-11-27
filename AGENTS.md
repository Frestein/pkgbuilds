# Repository conventions

Commit conventions are documented in
`docs/commit-conventions.org`; read them before drafting a commit message.
Version bumps are handled by `scripts/bump-pkgver.py`; see
`docs/bump-pkgver.org`.

## telegram-tdlib version bumps

- Bump `telegram-tdlib` by exactly one upstream version at a time. Never skip
  versions (for example, do not jump from 1.8.68 directly to 1.8.70).
- This is required by `telega.el`, which does not correctly handle versions
  newer than the ones it supports.
- When nvchecker reports several versions ahead, use `nvtake` with an explicit
  version exactly as nvchecker reports it, including any `v` prefix
  (`nvtake telegram_tdlib=v1.8.69`), so the remaining versions stay pending.
- Never install `telegram-tdlib` while building or verifying it. The user
  installs the needed version personally; `telega.el` does not handle TDLib
  downgrades correctly, so no host install or `pacman -U` is performed here.
