"""Shared hook plumbing: JSON on stdin, JSON on stdout, and a small per-tool-call hand-off store.

The PreToolUse hook expands a compact program and rewrites the tool input. The PostToolUse hook
(a separate process) then tells the model what really changed. They share the diff through a tiny
file keyed by tool_use_id under the state directory.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from ..apply import ApplyError, CFError, Plan, Workspace, unified_diff

STATE_TTL_SECONDS = 24 * 3600


def state_dir() -> Path:
    env = os.environ.get("OUTPUT_COMPRESSION_STATE_DIR")
    if env:
        return Path(env)
    return Path(os.path.expanduser("~")) / ".local" / "share" / "output-compression" / "state"


def _safe_id(tool_use_id) -> str | None:
    if not isinstance(tool_use_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool_use_id):
        return None
    return tool_use_id


def save_pending(tool_use_id, data: dict) -> None:
    key = _safe_id(tool_use_id)
    if key is None:
        return
    d = state_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = time.time()
    for p in d.glob("*.json"):  # drop stale hand-offs
        try:
            if now - p.stat().st_mtime > STATE_TTL_SECONDS:
                p.unlink()
        except OSError:
            pass
    fd = os.open(d / f"{key}.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data))


def pop_pending(tool_use_id):
    key = _safe_id(tool_use_id)
    if key is None:
        return None
    p = state_dir() / f"{key}.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        p.unlink()
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def deny_reason(err: Exception) -> str:
    if isinstance(err, CFError):
        what = f"the compact program is malformed ({err})"
    elif isinstance(err, ApplyError):
        what = f"the compact program cannot be applied safely ({err})"
    else:
        what = f"the compact program could not be expanded ({type(err).__name__}: {err})"
    return (
        f"output-compression: {what}. Nothing was written. "
        "Retry with a normal edit (full file content, or old_string/new_string, or a normal patch), "
        "or fix the compact program and send it again."
    )


def deny_output(err: Exception) -> dict:
    """PreToolUse answer that refuses a compact program (same shape for Claude Code and Codex)."""
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": deny_reason(err),
        }
    }


def summarize(plan: Plan) -> str:
    kinds: dict = {}
    for c in plan.changed:
        kinds.setdefault(c.kind, []).append(c.path)
    if not kinds:
        return "no file content changed"
    return "; ".join(f"{k}: {', '.join(v)}" for k, v in kinds.items())


def pending_record(plan: Plan, max_chars: int) -> dict:
    return {"summary": summarize(plan), "diff": unified_diff(plan, max_chars)}


def followup_text(rec: dict) -> str:
    diff = rec.get("diff") or "(no textual change)"
    return (
        "output-compression expanded your compact program into a normal edit and it was applied "
        f"({rec.get('summary', '')}). This is the patch that is now on disk; use it, not the "
        "compact program, when you refer back to these changes:\n" + diff
    )


def workspace_for(payload: dict) -> Workspace:
    root = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return Workspace(root)


def read_payload(stream=None) -> dict:
    data = (stream or sys.stdin).read()
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError("hook input is not a JSON object")
    return obj


def emit(obj) -> None:
    if obj is not None:
        sys.stdout.write(json.dumps(obj))
        sys.stdout.write("\n")
        sys.stdout.flush()
