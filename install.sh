#!/usr/bin/env bash
# output-compression installer: Python package in a private venv + hooks/snippets for Claude Code and/or Codex.
#
#   ./install.sh                install for whatever is on PATH (claude and/or codex); no flags needed
#   ./install.sh --check        check that the install works (alias: --doctor); changes nothing
#   ./install.sh --dry-run      print what would change; change nothing
#   ./install.sh --uninstall    remove only what this installer added (marker based)
#   ./install.sh --claude-only | --codex-only
#   ./install.sh --with-mcp     also register the apply_compact MCP tool with Claude Code (via "claude mcp add")
#
# User-level config only (~/.claude or $CLAUDE_CONFIG_DIR, ~/.codex or $CODEX_HOME). No sudo. Honors $HOME.
# Every config file it edits is first copied to <file>.bak-output-compression-YYYYMMDD-HHMMSS.
# Set NO_COLOR=1 for plain output. Set PYTHON=/path/to/python3.x to pick a specific Python.
if [ -z "${BASH_VERSION:-}" ]; then
  echo "This installer needs bash. Run it like this:  bash install.sh" >&2
  exit 1
fi
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=install
DRY=0
ONLY=""
WITH_MCP=0

# ---- output helpers (color only on a terminal, and never with NO_COLOR) ---------------------------------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-}" != dumb ]; then
  B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; N=$'\033[0m'; export OC_COLOR=1
else
  B=""; G=""; Y=""; R=""; D=""; N=""; export OC_COLOR=0
fi
if [ -t 2 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-}" != dumb ]; then EY=$'\033[33m'; ER=$'\033[31m'; EN=$'\033[0m'; else EY=""; ER=""; EN=""; fi

say()   { printf '%s\n' "$*"; }
step()  { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
ok()    { printf '  %s✓%s %s\n' "$G" "$N" "$*"; }
info()  { printf '  %s-%s %s\n' "$D" "$N" "$*"; }
warn()  { printf '  %swarning:%s %s\n' "$EY" "$EN" "$*" >&2; }
plan()  { printf '  [dry-run] would: %s\n' "$*"; }
die()   { QUIET_EXIT=1; printf '\n%serror:%s %s\n' "$ER" "$EN" "$1" >&2; if [ -n "${2:-}" ]; then printf '  How to fix: %s\n' "$2" >&2; fi; exit 1; }
usage() { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; }

CURRENT_STEP="starting"
QUIET_EXIT=0
on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "$QUIET_EXIT" = 0 ]; then on_error; fi
}
on_error() {
  printf '\n%sSomething went wrong while: %s%s\n' "$ER" "$CURRENT_STEP" "$EN" >&2
  printf '  The message just above says what failed. Config files are backed up before every change\n' >&2
  printf '  (*.bak-output-compression-* next to them). Your edits keep working either way.\n' >&2
  printf '  Next: fix the problem and run ./install.sh again, or run ./install.sh --check to see the state,\n' >&2
  printf '  or ./install.sh --uninstall to remove everything this installer added.\n' >&2
}
trap 'on_exit' EXIT

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --uninstall) MODE=uninstall ;;
    --check|--doctor) MODE=check ;;
    --claude-only) [ "$ONLY" = codex ] && { QUIET_EXIT=1; echo "error: --claude-only and --codex-only can't be used together" >&2; exit 2; }; ONLY=claude ;;
    --codex-only)  [ "$ONLY" = claude ] && { QUIET_EXIT=1; echo "error: --claude-only and --codex-only can't be used together" >&2; exit 2; }; ONLY=codex ;;
    --with-mcp) WITH_MCP=1 ;;
    -h|--help) usage; exit 0 ;;
    *) QUIET_EXIT=1; echo "error: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

[ -n "${HOME:-}" ] || die "HOME is not set, so I don't know where your settings live." "run this from a normal terminal session."
[ -d "$HOME" ] || die "HOME ($HOME) is not a folder." "run this from a normal terminal session."

DATA="${OUTPUT_COMPRESSION_HOME:-$HOME/.local/share/output-compression}"
VENV="$DATA/venv"
VPY="$VENV/bin/python"
MANIFEST="$DATA/manifest.json"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
STAMP="$(date +%Y%m%d-%H%M%S)"

py_fix() {
  case "$(uname -s 2>/dev/null)" in
    Darwin) echo "install Python 3.10 or newer: 'brew install python' (https://brew.sh) or https://www.python.org/downloads/ , then run ./install.sh again" ;;
    *) if command -v apt-get >/dev/null 2>&1; then echo "install it with: sudo apt install python3 python3-venv   then run ./install.sh again"
       elif command -v dnf >/dev/null 2>&1; then echo "install it with: sudo dnf install python3   then run ./install.sh again"
       else echo "install Python 3.10 or newer from your package manager or https://www.python.org/downloads/ , then run ./install.sh again"; fi ;;
  esac
}

# ------------------------------------------------------------------------------------------ 1. checks
CURRENT_STEP="checking your computer"
[ "$DRY" = 1 ] && say "${B}Dry run:${N} nothing will be changed (dry run)."
step "Step 1: Checking your computer"

PY3="${PYTHON:-$(command -v python3 || command -v python || true)}"
[ -n "$PY3" ] && command -v "$PY3" >/dev/null 2>&1 || die "Python 3 was not found." "$(py_fix)"
if ! "$PY3" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
  PYV="$("$PY3" -V 2>&1 | head -n1 || true)"; [ -n "$PYV" ] || PYV="not a working Python"
  die "Python 3.10 or newer is needed, but $PY3 is $PYV." \
      "$(py_fix). If a newer one is already installed under another name, run: PYTHON=python3.12 ./install.sh"
fi
ok "Python: $("$PY3" -V 2>&1 | head -n1) ($PY3)"
ok "bash: $BASH_VERSION"
if [ "$MODE" = install ] && [ ! -x "$VPY" ] && ! "$PY3" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  die "Python's 'venv' module is missing, so I can't make the private Python environment." \
      "on Debian/Ubuntu: sudo apt install python3-venv  (or python3.X-venv for your version), then run ./install.sh again"
fi
[ -w "$HOME" ] || die "your home folder ($HOME) is not writable." "check its permissions, then run ./install.sh again"
if command -v gh >/dev/null 2>&1; then ok "gh: found (used to download updates)"
elif command -v git >/dev/null 2>&1; then ok "git: found (used to download updates)"
else info "gh / git: not found (only needed to download updates; this install does not need them)"; fi

HAVE_CLAUDE=0; HAVE_CODEX=0
command -v claude >/dev/null 2>&1 && HAVE_CLAUDE=1
command -v codex  >/dev/null 2>&1 && HAVE_CODEX=1
if [ "$HAVE_CLAUDE" = 1 ]; then ok "Claude Code: found ($(claude --version 2>/dev/null | head -n1 || echo claude))"
else info "Claude Code: not found (the 'claude' command is not on your PATH)"; fi
if [ "$HAVE_CODEX" = 1 ]; then ok "Codex: found ($(codex --version 2>/dev/null | head -n1 || echo codex))"
else info "Codex: not found (the 'codex' command is not on your PATH)"; fi
INSTALL_HELP="Claude Code: https://code.claude.com/docs/en/setup   Codex: https://github.com/openai/codex"

WANT_CLAUDE=0; WANT_CODEX=0
if [ "$MODE" = install ]; then
  case "$ONLY" in
    claude) [ "$HAVE_CLAUDE" = 1 ] || die "--claude-only given but 'claude' is not on PATH." "install Claude Code ($INSTALL_HELP), open a new terminal, then run ./install.sh again"; WANT_CLAUDE=1 ;;
    codex)  [ "$HAVE_CODEX"  = 1 ] || die "--codex-only given but 'codex' is not on PATH." "install Codex ($INSTALL_HELP), open a new terminal, then run ./install.sh again"; WANT_CODEX=1 ;;
    *) WANT_CLAUDE=$HAVE_CLAUDE; WANT_CODEX=$HAVE_CODEX ;;
  esac
else   # uninstall / check look at config files even if the CLI is gone from PATH
  case "$ONLY" in
    claude) WANT_CLAUDE=1 ;;
    codex)  WANT_CODEX=1 ;;
    *) WANT_CLAUDE=1; WANT_CODEX=1 ;;
  esac
fi

# setup_config / doctor run on the system python straight from the repo, so they work before the venv exists
# (and in --dry-run, and when the venv is broken).
cfg() {
  local extra=()
  [ "$DRY" = 1 ] && extra+=(--dry-run)
  local out
  out="$(PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config "$@" --stamp "$STAMP" --manifest "$MANIFEST" ${extra[@]+"${extra[@]}"})"
  case "$out" in
    would*) printf '  [dry-run] %s\n' "$out" ;;
    *) ok "$out" ;;
  esac
}
manifest_set() {  # manifest_set KEY VALUE
  PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config manifest-set --manifest "$MANIFEST" --key "$1" --value "$2" >/dev/null
}
mcp_registered() {
  [ -f "$MANIFEST" ] && PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config manifest-get --manifest "$MANIFEST" --key "mcp_claude" 2>/dev/null | grep -qx 1
}
doctor() {
  local args=(--python "$VPY" --manifest "$MANIFEST")
  [ "$WANT_CLAUDE" = 1 ] && args+=(--claude-settings "$CLAUDE_DIR/settings.json" --claude-md "$CLAUDE_DIR/CLAUDE.md")
  [ "$WANT_CODEX" = 1 ] && args+=(--codex-hooks "$CODEX_DIR/hooks.json" --codex-md "$CODEX_DIR/AGENTS.md")
  PYTHONPATH="$REPO/src" "$PY3" -m output_compression.doctor "${args[@]}"
}

# ------------------------------------------------------------------------------------------ check
if [ "$MODE" = check ]; then
  CURRENT_STEP="checking the install"
  step "Step 2: Checking the install"
  if [ ! -e "$DATA" ]; then
    die "output-compression is not installed for this user (nothing at $DATA)." "run ./install.sh"
  fi
  QUIET_EXIT=1
  if doctor; then exit 0; else exit 1; fi
fi

# ------------------------------------------------------------------------------------------ install
if [ "$MODE" = install ]; then
  CURRENT_STEP="setting up the private Python"
  step "Step 2: Setting up a private Python for the hooks"
  info "location: $DATA (your system Python is not changed)"
  if [ "$DRY" = 1 ]; then
    plan "create venv $VENV and install the package from $REPO"
  else
    mkdir -p "$DATA"
    if [ ! -x "$VPY" ]; then
      "$PY3" -m venv "$VENV" >"$DATA/venv.log" 2>&1 || die "could not create the private Python at $VENV (details: $DATA/venv.log)." \
        "on Debian/Ubuntu install python3-venv; otherwise delete $DATA and run ./install.sh again"
    fi
    if "$VPY" -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps "$REPO" >"$DATA/pip.log" 2>&1; then
      ok "installed the package"
    else
      info "pip could not install it (offline?), so I copied the package instead. Details: $DATA/pip.log"
      SITE="$("$VPY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
      rm -rf "$DATA/lib"; mkdir -p "$DATA/lib"
      cp -R "$REPO/src/output_compression" "$DATA/lib/"
      printf '%s\n' "$DATA/lib" > "$SITE/output_compression_local.pth"
      ok "copied the package to $DATA/lib"
    fi
    "$VPY" -c 'import output_compression' >/dev/null 2>&1 || die "the private Python cannot load the package." "delete $DATA and run ./install.sh again"
    : > "$DATA/.installed-by-output-compression"
  fi

  step "Step 3: Connecting it to your AI tools"
  if [ "$WANT_CLAUDE" = 1 ]; then
    CURRENT_STEP="connecting Claude Code"
    say "  Claude Code:"
    cfg hooks-install --kind claude --file "$CLAUDE_DIR/settings.json" --python "$VPY"
    cfg md-install --file "$CLAUDE_DIR/CLAUDE.md" --snippet "$REPO/integrations/claude/CLAUDE.md"
    [ "$DRY" = 1 ] || manifest_set configured_claude 1
    if [ "$WITH_MCP" = 1 ]; then
      if [ "$DRY" = 1 ]; then
        plan "claude mcp add --scope user --transport stdio output-compression -- $VPY -m output_compression.mcp_server"
      else
        if mcp_registered; then claude mcp remove --scope user output-compression >/dev/null 2>&1 || true; fi  # only our own earlier registration
        manifest_set mcp_claude 0
        if claude mcp add --scope user --transport stdio output-compression -- "$VPY" -m output_compression.mcp_server >/dev/null 2>&1; then
          manifest_set mcp_claude 1; ok "registered the apply_compact MCP tool (user scope)"
        else
          warn "'claude mcp add' failed (maybe a server named output-compression already exists); the hooks are installed, the MCP tool is not"
        fi
      fi
    fi
  fi
  if [ "$WANT_CODEX" = 1 ]; then
    CURRENT_STEP="connecting Codex"
    say "  Codex:"
    cfg hooks-install --kind codex --file "$CODEX_DIR/hooks.json" --python "$VPY"
    cfg md-install --file "$CODEX_DIR/AGENTS.md" --snippet "$REPO/integrations/codex/AGENTS.md"
    [ "$DRY" = 1 ] || manifest_set configured_codex 1
    if [ "$WITH_MCP" = 1 ]; then
      info "the Codex MCP tool is not registered automatically; see $REPO/integrations/codex/mcp-snippet.toml"
    fi
  fi
  if [ "$WANT_CLAUDE" = 0 ] && [ "$WANT_CODEX" = 0 ]; then
    say "  ${Y}Neither Claude Code nor Codex was found${N}, so I installed the Python package only."
    say "  To finish: install Claude Code or Codex ($INSTALL_HELP),"
    say "  open a new terminal so the 'claude' / 'codex' command is found, then run ./install.sh again."
    say "  (The instruction snippets are in $REPO/integrations/ if you want to read them.)"
  fi

  if [ "$DRY" = 1 ]; then
    say ""
    say "Dry run finished. Nothing was changed. Run ./install.sh to install for real."
    exit 0
  fi

  CURRENT_STEP="testing the install"
  step "Step 4: Testing that it works"
  QUIET_EXIT=1
  if ! doctor; then
    say ""
    say "${R}The install finished, but the check above found a problem.${N} Your edits keep working (the hooks step aside when they can't run)."
    exit 1
  fi

  say ""
  if [ "$WANT_CLAUDE" = 0 ] && [ "$WANT_CODEX" = 0 ]; then
    say "${Y}${B}Half done.${N} The Python part is installed, but there is no AI tool to connect it to yet."
    say "  Install Claude Code or Codex, open a new terminal, then run ./install.sh again."
    exit 0
  fi
  say "${G}${B}All done!${N} What to do next:"
  if [ "$WANT_CLAUDE" = 1 ]; then say "  - Claude Code: restart it (or open a new session) so it picks up the change."; fi
  if [ "$WANT_CODEX" = 1 ]; then say "  - Codex: start it, type /hooks, and trust the two new output-compression hooks (Codex skips hooks you have not trusted)."; fi
  say "  - Nothing else to do: the AI decides when a compact edit is worth it."
  say "  - Check it any time:  ./install.sh --check      Remove it:  ./install.sh --uninstall"
  exit 0
fi

# ------------------------------------------------------------------------------------------ uninstall
step "Step 2: Removing output-compression"
info "only the entries this installer added are removed; your other settings stay as they are"
if [ "$WANT_CLAUDE" = 1 ]; then
  CURRENT_STEP="removing it from Claude Code"
  say "  Claude Code:"
  cfg hooks-uninstall --file "$CLAUDE_DIR/settings.json"
  cfg md-uninstall --file "$CLAUDE_DIR/CLAUDE.md"
  if mcp_registered; then
    if [ "$DRY" = 1 ]; then
      plan "claude mcp remove --scope user output-compression"
    elif [ "$HAVE_CLAUDE" = 1 ]; then
      if claude mcp remove --scope user output-compression >/dev/null 2>&1; then ok "removed the MCP tool registration"; manifest_set mcp_claude 0; else warn "'claude mcp remove' failed"; fi
    else
      warn "an MCP registration exists but 'claude' is not on PATH; remove it later with: claude mcp remove --scope user output-compression"
    fi
  fi
  if [ "$DRY" = 0 ] && [ -f "$MANIFEST" ]; then manifest_set configured_claude 0; fi
fi
if [ "$WANT_CODEX" = 1 ]; then
  CURRENT_STEP="removing it from Codex"
  say "  Codex:"
  cfg hooks-uninstall --file "$CODEX_DIR/hooks.json"
  cfg md-uninstall --file "$CODEX_DIR/AGENTS.md"
  if [ "$DRY" = 0 ] && [ -f "$MANIFEST" ]; then manifest_set configured_codex 0; fi
fi

# remove our own install dir last, and only if it is ours
CURRENT_STEP="deleting the private Python"
if [ -z "$ONLY" ] && [ -e "$DATA" ]; then
  if [ -f "$DATA/.installed-by-output-compression" ] && [ "$(basename "$DATA")" = output-compression ]; then
    if [ "$DRY" = 1 ]; then plan "delete $DATA"; else rm -rf -- "$DATA"; ok "removed $DATA"; fi
  else
    warn "$DATA is not marked as ours; leaving it alone"
  fi
fi
say ""
if [ "$DRY" = 1 ]; then
  say "Dry run finished. Nothing was changed."
else
  say "${G}${B}Removed.${N} Restart Claude Code / Codex to finish. Backups (*.bak-output-compression-*) were left next to the files they came from."
fi
