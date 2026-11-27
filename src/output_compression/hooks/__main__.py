"""python -m output_compression.hooks {claude-pre,claude-post,codex-pre,codex-post}

Reads the hook JSON from stdin and prints the hook's JSON answer (or nothing) to stdout. Always exits 0
once the input was understood: non-CF input is passed through silently, CF that cannot be applied is
reported as a deny decision. A pre hook that crashes or cannot read its input exits 2, which blocks the call on every version (a post hook never blocks a call; if its input is unreadable it prints an error and exits non-zero, which Claude Code and Codex treat as a non-blocking hook error).
"""
from __future__ import annotations

import sys

from . import claude, codex, common

BLOCK = 2   # exit 2 blocks the tool call on every Claude Code / Codex version (stderr is shown as the reason)

HANDLERS = {
    "claude-pre": claude.pre,
    "claude-post": claude.post,
    "codex-pre": codex.pre,
    "codex-post": codex.post,
}


def main(argv=None, stdin=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in HANDLERS:
        print(f"usage: python -m output_compression.hooks {{{','.join(HANDLERS)}}}", file=sys.stderr)
        return 64
    try:
        payload = common.read_payload(stdin)
    except Exception as e:
        print(f"output-compression: cannot read hook input: {e}", file=sys.stderr)
        return BLOCK
    try:
        out = HANDLERS[argv[0]](payload)
    except Exception as e:  # a post hook must never break the session; a pre hook already guards itself
        print(f"output-compression: hook error: {type(e).__name__}: {e}", file=sys.stderr)
        return BLOCK if argv[0].endswith("pre") else 0
    common.emit(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
