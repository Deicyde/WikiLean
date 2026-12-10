#!/bin/sh
# Install the wikilean command, then set it up:
#
#   curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
#
# In order: it stops on Windows; installs uv with astral.sh's own installer if
# uv is missing; installs (or upgrades) the wikilean command with uv; puts uv's
# tool directory on your PATH; and runs `wikilean start`, which asks before it
# does anything else. It never uses sudo and writes only under your home
# directory. To do it by hand instead, see worker/README.md.
set -eu

source="git+https://github.com/Deicyde/WikiLean#subdirectory=worker"
# For tests only: install from a local checkout's worker/ directory instead.
if [ -n "${WIKILEAN_INSTALL_SOURCE:-}" ]; then source=$WIKILEAN_INSTALL_SOURCE; fi

say() { printf '%s\n' "$*"; }
die() { printf 'wikilean install: %s\n' "$*" >&2; exit 1; }

case "$(uname -s)" in
  Darwin | Linux) ;;
  CYGWIN* | MINGW* | MSYS* | Windows*)
    die "Windows is not supported. Install WSL (https://learn.microsoft.com/windows/wsl/install) and run this line in it." ;;
  *) die "$(uname -s) is not supported; wikilean runs on macOS and Linux." ;;
esac

# uv's installer puts it in ~/.local/bin, which may not be on PATH yet.
PATH="$HOME/.local/bin:$PATH"
if ! command -v uv > /dev/null 2>&1; then
  say "Installing uv, which installs Python tools (https://docs.astral.sh/uv/)."
  command -v curl > /dev/null 2>&1 || die "this needs curl."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  command -v uv > /dev/null 2>&1 || die "uv did not install; see https://docs.astral.sh/uv/getting-started/installation/"
fi

say "Installing the wikilean command."
# --reinstall: the version number does not change with every commit, and this is tiny.
uv tool install --quiet --reinstall --python 3.12 "$source"

bin=$(uv tool dir --bin)
case ":$PATH:" in
  *":$bin:"*) ;;
  *) PATH="$bin:$PATH" ;;
esac
# For new terminals: adds the directory to your shell's startup file if it is not there.
uv tool update-shell --quiet > /dev/null 2>&1 || say "Add $bin to your PATH to run wikilean in a new terminal."

# Piped into sh, standard input is this script; the questions need the terminal.
if (: < /dev/tty) 2> /dev/null; then
  exec wikilean start < /dev/tty
fi
say "Installed. Run \`wikilean start\` in a terminal to set it up."
