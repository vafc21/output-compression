"""python -m output_compression.hooks {claude-pre,claude-post,codex-pre,codex-post}

Reads the hook JSON from stdin and prints the hook's JSON answer (or nothing) to stdout.

Fail-open design: this script never blocks an ordinary edit. It always exits 0.
- Input that is not a compact (CF) program is passed through untouched (no output).
- A CF program that cannot be applied safely is answered with a "deny" decision, so raw compact text is
  never written into a file. Ordinary Write/Edit/apply_patch calls are not affected by that.
- If the hook input cannot be read, or the hook itself crashes, it prints a one-line note to stderr and
  exits 0 with no output, so the tool call goes ahead unchanged (for a crashed pre hook whose input is
  a CF program, it still denies instead of letting the raw program be written).
If the venv python is missing or the package cannot be imported, the hook command fails to start;
both Claude Code (without onFailure "block", which the installer no longer sets) and Codex then let the
tool call go ahead.
"""
from __future__ import annotations

import sys

from . import claude, codex, common

HANDLERS = {
    "claude-pre": claude.pre,
    "claude-post": claude.post,
    "codex-pre": codex.pre,
    "codex-post": codex.post,
}


def _is_cf_call(name: str, payload) -> bool:
    """Best effort: does this pre-hook payload carry a CF program? False on any doubt."""
    try:
        from ..apply import looks_like_cf
        ti = payload.get("tool_input") if isinstance(payload, dict) else None
        if not isinstance(ti, dict):
            return False
        if name == "claude-pre":
            text = ti.get("content") if payload.get("tool_name") == "Write" else ti.get("new_string")
        else:
            text = ti.get("command")
        return isinstance(text, str) and looks_like_cf(text)
    except Exception:
        return False


def main(argv=None, stdin=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in HANDLERS:
        print(f"usage: python -m output_compression.hooks {{{','.join(HANDLERS)}}}", file=sys.stderr)
        return 64
    name = argv[0]
    try:
        payload = common.read_payload(stdin)
    except Exception as e:
        print(f"output-compression: could not read the hook input ({e}); letting the tool call go ahead unchanged",
              file=sys.stderr)
        return 0
    try:
        out = HANDLERS[name](payload)
    except Exception as e:
        if name.endswith("pre") and _is_cf_call(name, payload):
            out = common.deny_output(e)   # never let a raw compact program be written
        else:
            print(f"output-compression: hook error ({type(e).__name__}: {e}); letting the tool call go ahead unchanged",
                  file=sys.stderr)
            return 0
    try:
        common.emit(out)
    except Exception as e:
        print(f"output-compression: could not write the hook answer ({e})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
