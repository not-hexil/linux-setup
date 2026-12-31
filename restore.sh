#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Starts the installer. It takes no options: everything is chosen on screen.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

fail() { echo "$*" >&2; exit 1; }
(($# == 0)) || fail "restore.sh takes no options: run it and choose on screen."
((EUID != 0)) || fail "Run this as your normal user, not as root."
[[ -t 0 && -t 1 ]] || fail "Run this in a terminal."
command -v pacman >/dev/null || fail "This needs an Arch-based system (pacman)."
command -v sudo >/dev/null || fail "This needs sudo. As root: pacman -S sudo, then allow your user to use it."

if ! command -v python3 >/dev/null; then
  echo "The installer needs Python. This updates the system and installs it."
  sudo pacman -Syu --needed python
fi
exec python3 -I installer/tui.py
