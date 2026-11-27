#!/usr/bin/env bash
# output-compression installer: Python package in a private venv + hooks/snippets for Claude Code and/or Codex.
#
#   ./install.sh                install for whatever is on PATH (claude and/or codex)
#   ./install.sh --dry-run      print what would change; change nothing
#   ./install.sh --uninstall    remove only what this installer added (marker based)
#   ./install.sh --claude-only | --codex-only
#   ./install.sh --with-mcp     also register the apply_compact MCP tool with Claude Code (via "claude mcp add")
#
# User-level config only (~/.claude or $CLAUDE_CONFIG_DIR, ~/.codex or $CODEX_HOME). No sudo. Honors $HOME.
# Every config file it edits is first copied to <file>.bak-output-compression-YYYYMMDD-HHMMSS.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=install
DRY=0
ONLY=""
WITH_MCP=0

usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --uninstall) MODE=uninstall ;;
    --claude-only) [ "$ONLY" = codex ] && { echo "error: --claude-only and --codex-only conflict" >&2; exit 2; }; ONLY=claude ;;
    --codex-only)  [ "$ONLY" = claude ] && { echo "error: --claude-only and --codex-only conflict" >&2; exit 2; }; ONLY=codex ;;
    --with-mcp) WITH_MCP=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

: "${HOME:?HOME must be set}"
[ -d "$HOME" ] || { echo "error: HOME ($HOME) is not a directory" >&2; exit 1; }

DATA="${OUTPUT_COMPRESSION_HOME:-$HOME/.local/share/output-compression}"
VENV="$DATA/venv"
VPY="$VENV/bin/python"
MANIFEST="$DATA/manifest.json"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
STAMP="$(date +%Y%m%d-%H%M%S)"

say()  { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }
plan() { printf '[dry-run] would: %s\n' "$*"; }

PY3="$(command -v python3 || command -v python || true)"
[ -n "$PY3" ] || die "python3 (3.10+) is required"
"$PY3" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "python 3.10+ is required (found $("$PY3" -V 2>&1))"

HAVE_CLAUDE=0; HAVE_CODEX=0
command -v claude >/dev/null 2>&1 && HAVE_CLAUDE=1
command -v codex  >/dev/null 2>&1 && HAVE_CODEX=1

WANT_CLAUDE=0; WANT_CODEX=0
if [ "$MODE" = install ]; then
  case "$ONLY" in
    claude) [ "$HAVE_CLAUDE" = 1 ] || die "--claude-only given but 'claude' is not on PATH"; WANT_CLAUDE=1 ;;
    codex)  [ "$HAVE_CODEX"  = 1 ] || die "--codex-only given but 'codex' is not on PATH";   WANT_CODEX=1 ;;
    *) WANT_CLAUDE=$HAVE_CLAUDE; WANT_CODEX=$HAVE_CODEX ;;
  esac
else   # uninstall cleans our entries from config files even if the CLI is gone from PATH
  case "$ONLY" in
    claude) WANT_CLAUDE=1 ;;
    codex)  WANT_CODEX=1 ;;
    *) WANT_CLAUDE=1; WANT_CODEX=1 ;;
  esac
fi

# setup_config runs on the system python straight from the repo, so it works before the venv exists (and in --dry-run).
cfg() {
  local extra=()
  [ "$DRY" = 1 ] && extra+=(--dry-run)
  PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config "$@" --stamp "$STAMP" --manifest "$MANIFEST" ${extra[@]+"${extra[@]}"}
}

mark_mcp() {  # mark_mcp claude 1|0
  PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config manifest-set --manifest "$MANIFEST" --key "mcp_$1" --value "$2" >/dev/null
}
mcp_registered() {
  [ -f "$MANIFEST" ] && PYTHONPATH="$REPO/src" "$PY3" -m output_compression.setup_config manifest-get --manifest "$MANIFEST" --key "mcp_$1" 2>/dev/null | grep -qx 1
}

version_ge() {  # version_ge A B  =>  A >= B   (python, so it does not depend on 'sort -V')
  "$PY3" -c 'import sys; t=lambda v: tuple(int(x) for x in v.split(".")[:3]); sys.exit(0 if t(sys.argv[1]) >= t(sys.argv[2]) else 1)' "$1" "$2"
}

if [ "$DRY" = 1 ]; then say "== dry run: nothing will be changed =="; fi
say "HOME:      $HOME"
say "install:   $DATA"
say "claude:    $([ "$HAVE_CLAUDE" = 1 ] && echo "found" || echo "not on PATH")   codex: $([ "$HAVE_CODEX" = 1 ] && echo "found" || echo "not on PATH")"

# ------------------------------------------------------------------------------------------ install
if [ "$MODE" = install ]; then
  # 1. package in a private venv (hook commands call this venv's python, not system site-packages)
  if [ "$DRY" = 1 ]; then
    plan "create venv $VENV and install the package from $REPO"
  else
    mkdir -p "$DATA"
    [ -x "$VPY" ] || "$PY3" -m venv "$VENV" || die "could not create venv at $VENV"
    if "$VPY" -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps "$REPO" >"$DATA/pip.log" 2>&1; then
      say "installed package into $VENV"
    else
      warn "pip install failed (offline?); falling back to a plain copy. Details: $DATA/pip.log"
      SITE="$("$VPY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
      rm -rf "$DATA/lib"; mkdir -p "$DATA/lib"
      cp -R "$REPO/src/output_compression" "$DATA/lib/"
      printf '%s\n' "$DATA/lib" > "$SITE/output_compression_local.pth"
      say "copied package to $DATA/lib (venv .pth)"
    fi
    "$VPY" -c 'import output_compression; print("import ok:", output_compression.__file__)' || die "installed package does not import"
    : > "$DATA/.installed-by-output-compression"
  fi

  # 2. Claude Code
  if [ "$WANT_CLAUDE" = 1 ]; then
    say "-- Claude Code"
    ON_FAIL=()
    cv="$(claude --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
    if [ -n "$cv" ] && ! version_ge "$cv" 2.1.295; then
      warn "Claude Code $cv is older than 2.1.295, which added onFailure \"block\". Installing the hook without it: a crashed decoder could then let raw compact text through. Please update Claude Code."
      ON_FAIL=(--no-on-failure)
    fi
    cfg hooks-install --kind claude --file "$CLAUDE_DIR/settings.json" --python "$VPY" ${ON_FAIL[@]+"${ON_FAIL[@]}"}
    cfg md-install --file "$CLAUDE_DIR/CLAUDE.md" --snippet "$REPO/integrations/claude/CLAUDE.md"
    if [ "$WITH_MCP" = 1 ]; then
      if [ "$DRY" = 1 ]; then
        plan "claude mcp add --scope user --transport stdio output-compression -- $VPY -m output_compression.mcp_server"
      else
        if mcp_registered claude; then claude mcp remove --scope user output-compression >/dev/null 2>&1 || true; mark_mcp claude 0; fi  # only our own earlier registration
        mark_mcp claude 0
        if claude mcp add --scope user --transport stdio output-compression -- "$VPY" -m output_compression.mcp_server; then
          mark_mcp claude 1; say "registered MCP tool apply_compact (user scope)"
        else
          warn "claude mcp add failed; hooks are installed, the MCP tool is not"
        fi
      fi
    fi
  fi

  # 3. Codex
  if [ "$WANT_CODEX" = 1 ]; then
    say "-- Codex"
    cfg hooks-install --kind codex --file "$CODEX_DIR/hooks.json" --python "$VPY"
    cfg md-install --file "$CODEX_DIR/AGENTS.md" --snippet "$REPO/integrations/codex/AGENTS.md"
    if [ "$WITH_MCP" = 1 ]; then
      say "note: the Codex MCP tool is not auto-registered; see $REPO/integrations/codex/mcp-snippet.toml"
    fi
  fi

  if [ "$WANT_CLAUDE" = 0 ] && [ "$WANT_CODEX" = 0 ]; then
    say "Neither 'claude' nor 'codex' is on PATH: installed the Python package only."
    say "Snippets to copy by hand: $REPO/integrations/"
  fi

  say ""
  say "Next steps:"
  if [ "$WANT_CLAUDE" = 1 ]; then say "  Claude Code: restart it (or open a new session) so it reads ~/.claude/settings.json and CLAUDE.md."; fi
  if [ "$WANT_CODEX" = 1 ]; then say "  Codex: start it, run /hooks and review + trust the new output-compression hooks (Codex skips untrusted hooks)."; fi
  say "  Undo any time with: ./install.sh --uninstall"
  exit 0
fi

# ------------------------------------------------------------------------------------------ uninstall
if [ "$WANT_CLAUDE" = 1 ]; then
  say "-- Claude Code"
  cfg hooks-uninstall --file "$CLAUDE_DIR/settings.json"
  cfg md-uninstall --file "$CLAUDE_DIR/CLAUDE.md"
  if mcp_registered claude; then
    if [ "$DRY" = 1 ]; then
      plan "claude mcp remove --scope user output-compression"
    elif [ "$HAVE_CLAUDE" = 1 ]; then
      if claude mcp remove --scope user output-compression; then say "removed MCP tool registration"; else warn "claude mcp remove failed"; fi
    else
      warn "an MCP registration exists but 'claude' is not on PATH; remove it with: claude mcp remove --scope user output-compression"
    fi
  fi
fi
if [ "$WANT_CODEX" = 1 ]; then
  say "-- Codex"
  cfg hooks-uninstall --file "$CODEX_DIR/hooks.json"
  cfg md-uninstall --file "$CODEX_DIR/AGENTS.md"
fi

# remove our own install dir last, and only if it is ours
if [ -z "$ONLY" ] && [ -e "$DATA" ]; then
  if [ -f "$DATA/.installed-by-output-compression" ] && [ "$(basename "$DATA")" = output-compression ]; then
    if [ "$DRY" = 1 ]; then plan "delete $DATA"; else rm -rf -- "$DATA"; say "removed $DATA"; fi
  else
    warn "$DATA is not marked as ours; leaving it alone"
  fi
fi
say "Config backups (*.bak-output-compression-*) were left next to the files they came from."
