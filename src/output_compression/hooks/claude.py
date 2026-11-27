"""Claude Code hooks (https://code.claude.com/docs/en/hooks).

PreToolUse on Write|Edit: if the new content is a CF program, decode it against the files under the
project directory and replace the tool input with the expanded normal form (updatedInput). Anything
that is not CF is passed through untouched (no output, exit 0). A CF program that is malformed or
unsafe is denied with a reason the model can act on; nothing is written.

PostToolUse on Write|Edit: hands the model the unified diff of what the hook expanded.
"""
from __future__ import annotations

from ..apply import ApplyError, CFError, edit_pair, looks_like_cf
from . import common

MAX_DIFF_CHARS = 24000


def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _remember(payload: dict, plan) -> None:
    try:
        common.save_pending(payload.get("tool_use_id"), common.pending_record(plan, MAX_DIFF_CHARS))
    except OSError:
        pass  # losing the follow-up diff must not block the edit


def pre(payload: dict):
    """Return the hook's JSON output, or None to pass the call through unchanged."""
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if tool not in ("Write", "Edit") or not isinstance(tool_input, dict):
        return None
    text = tool_input.get("content") if tool == "Write" else tool_input.get("new_string")
    if not isinstance(text, str) or not looks_like_cf(text):
        return None  # ordinary Write/Edit: do not touch it
    try:
        ws = common.workspace_for(payload)
        file_path = tool_input.get("file_path")
        if not isinstance(file_path, str) or not file_path:
            raise ApplyError("the tool call has no file_path")
        target = ws.rel(file_path)
        plan = ws.plan(text)
        if len(plan.changes) != 1 or plan.changes[0].path != target or plan.changes[0].new is None:
            names = ", ".join(c.path for c in plan.changes) or "(none)"
            raise ApplyError(
                f"a {tool} call can only carry a program for its own file {target!r}; this one touches {names}. "
                "Use one call per file, or the apply_compact MCP tool for several files or deletes"
            )
        change = plan.changes[0]
        if tool == "Write":
            new_input = {**tool_input, "content": change.new_raw}
        else:
            if change.old is None:   # new file through Edit: empty old_string creates it
                old_s, new_s = "", change.new_raw
            else:
                old_s, new_s = edit_pair(change.old_raw, change.new_raw)
            new_input = {**tool_input, "old_string": old_s, "new_string": new_s, "replace_all": False}
        _remember(payload, plan)
    except (CFError, ApplyError) as e:
        return _deny(common.deny_reason(e))
    except Exception as e:  # never let raw compact text through as file content
        return _deny(common.deny_reason(e))
    # No permissionDecision: the user's normal permission flow still decides, on the expanded input.
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": new_input}}


def post(payload: dict):
    tool = payload.get("tool_name")
    if tool not in ("Write", "Edit"):
        return None
    rec = common.pop_pending(payload.get("tool_use_id"))
    if rec is None:
        return None
    text = common.followup_text(rec)
    out = {"hookEventName": "PostToolUse", "additionalContext": text}
    resp = payload.get("tool_response")
    if isinstance(resp, str):
        # updatedToolOutput must match the tool's output shape; only a plain string is safe to extend.
        out["updatedToolOutput"] = resp.rstrip("\n") + "\n\n" + text
    return {"hookSpecificOutput": out}
