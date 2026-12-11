#!/bin/sh
# Install the wikilean command, then set it up:
#
#   curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
#
# In order: it stops on Windows; checks for git; installs uv with astral.sh's own
# installer if uv is missing; installs (or upgrades) the wikilean command with uv;
# adds uv's tool directory to your shell's startup file if it is not on your PATH
# (uv tool update-shell, which names the file it changed); and runs
# `wikilean start`, which asks before it does anything else. It never uses sudo
# and writes only under your home directory. To do it by hand instead, see
# worker/README.md.
#
# Everything is in main, called on the last line, so a download cut short runs nothing.
set -eu

say() { printf '%s\n' "$*"; }
die() { printf 'wikilean install: %s\n' "$*" >&2; exit 1; }

main() {
  # The PATH your terminal has; uv tool update-shell compares against this one.
  original_path=$PATH
  source="git+https://github.com/Deicyde/WikiLean#subdirectory=worker"
  # For tests only: install from a local checkout's worker/ directory instead.
  if [ -n "${WIKILEAN_INSTALL_SOURCE:-}" ]; then source=$WIKILEAN_INSTALL_SOURCE; fi

  os=$(uname -s)
  case "$os" in
    Darwin | Linux) ;;
    CYGWIN* | MINGW* | MSYS* | Windows*)
      die "Windows is not supported. Install WSL (https://learn.microsoft.com/windows/wsl/install) and run this line in it." ;;
    *) die "$os is not supported; wikilean runs on macOS and Linux." ;;
  esac

  # On a Mac without the command-line tools, /usr/bin/git is a stub that only offers to install them.
  if [ "$os" = Darwin ] && ! xcode-select -p > /dev/null 2>&1; then
    die "this needs Apple's command-line tools (they include git). Run \`xcode-select --install\`, then paste this line again."
  fi
  command -v git > /dev/null 2>&1 || die "this needs git. Install it with your package manager (for example \`sudo apt install git\`), then paste this line again."

  # uv goes in ~/.local/bin, which may not be on PATH yet; the startup file is seen to below.
  PATH="$HOME/.local/bin:$PATH"
  if ! command -v uv > /dev/null 2>&1; then
    say "Installing uv, which installs Python tools (https://docs.astral.sh/uv/)."
    command -v curl > /dev/null 2>&1 || die "this needs curl."
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh
    command -v uv > /dev/null 2>&1 || die "uv did not install; see https://docs.astral.sh/uv/getting-started/installation/"
  fi
  uv=$(command -v uv)

  say "Installing the wikilean command."
  # --reinstall: the version number does not change with every commit, and this is tiny.
  # --no-cache: otherwise uv keeps a full copy of the repository in its cache (about 700 MB).
  "$uv" tool install --quiet --reinstall --no-cache --python 3.12 "$source"

  bin=$("$uv" tool dir --bin)
  on_path=yes
  case ":$original_path:" in
    *":$bin:"*) ;;
    *) on_path=no ;;
  esac
  # Only when XDG_BIN_HOME or UV_TOOL_BIN_DIR sends the tools somewhere other than uv itself.
  uv_dir=$(dirname "$uv")
  if [ "$uv_dir" != "$bin" ]; then
    case ":$original_path:" in
      *":$uv_dir:"*) ;;
      *) say "Add $uv_dir to your PATH too, so wikilean can find uv in a new terminal." ;;
    esac
  fi
  added=no
  if [ "$on_path" = no ]; then
    # With your own PATH, so uv sees the directory is missing and adds it.
    if PATH="$original_path" "$uv" tool update-shell; then
      # the new terminal is said once, last, where it is seen
      say "uv added $bin to your PATH in the startup file(s) named above."
      added=yes
    else
      say "Add $bin to your PATH (in your shell's startup file), then open a new terminal, to run wikilean there."
    fi
  fi

  # Piped into sh, standard input is this script; the questions need the terminal.
  # By its full path: this shell's PATH may not have it, and your terminal's does not yet.
  if (: < /dev/tty) 2> /dev/null; then
    status=0
    "$bin/wikilean" start < /dev/tty || status=$?
    if [ "$added" = yes ]; then
      say ""
      say "Open a new terminal before you run wikilean there: uv has only just put it on your PATH."
    fi
    exit "$status"
  fi
  if [ "$added" = yes ]; then
    say "Installed. Open a new terminal, run \`wikilean start\` to set it up, then contribute with: wikilean work --loop"
  else
    say "Installed. In a terminal, run \`wikilean start\` to set it up, then contribute with: wikilean work --loop"
  fi
}

main "$@"
