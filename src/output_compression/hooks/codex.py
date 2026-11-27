"""Codex hooks (https://learn.chatgpt.com/docs/hooks).

PreToolUse on apply_patch: if tool_input.command is a CF program (not a normal "*** Begin Patch"
body), expand it into a real apply_patch body and return it as updatedInput.command. Normal patches
pass through untouched. Malformed or unsafe CF is denied; nothing is written.

PostToolUse on apply_patch: adds the unified diff as additionalContext.
"""
from __future__ import annotations

from ..apply import ApplyError, CFError, looks_like_cf, to_apply_patch
from . import common

MAX_DIFF_CHARS = 9000  # Codex trims model-visible hook output at roughly 2,500 tokens by default


def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def pre(payload: dict):
    if payload.get("tool_name") != "apply_patch":
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    cmd = tool_input.get("command")
    if not isinstance(cmd, str) or not looks_like_cf(cmd):
        return None
    try:
        ws = common.workspace_for(payload)
        plan = ws.plan(cmd)
        if not plan.changed:
            raise ApplyError("the program does not change any file")
        patch = to_apply_patch(plan)
        try:
            common.save_pending(payload.get("tool_use_id"), common.pending_record(plan, MAX_DIFF_CHARS))
        except OSError:
            pass  # losing the follow-up diff must not block the edit
    except Exception as e:
        return _deny(common.deny_reason(e))
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "updatedInput": {**tool_input, "command": patch},
        }
    }


def post(payload: dict):
    if payload.get("tool_name") != "apply_patch":
        return None
    rec = common.pop_pending(payload.get("tool_use_id"))
    if rec is None:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": common.followup_text(rec)}}
