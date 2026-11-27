"""Tiny stdio MCP server with one tool, apply_compact.

Model Context Protocol over stdio: newline-delimited JSON-RPC 2.0 messages (spec 2025-06-18,
https://modelcontextprotocol.io/specification/2025-06-18/basic/transports). No third-party dependencies.

Tool: apply_compact(program, dry_run=false)
  Decodes a CF program against the files under the workspace root, applies it atomically (or applies
  nothing and returns an error), and returns a short summary plus the unified diff. The diff is what
  goes back into the model's context: a normal patch, not the compact program.

Workspace root: $OUTPUT_COMPRESSION_ROOT if set, otherwise the server's current directory.
"""
from __future__ import annotations

import json
import os
import sys

from . import __version__
from .apply import ApplyError, CFError, Workspace, unified_diff

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_DIFF_CHARS = 24000

TOOL = {
    "name": "apply_compact",
    "description": (
        "Apply a compact CF edit program (ops %new %rep %ins %del %rm ... %end, optional !macros and %cp) "
        "to files under the project directory. Atomic: if any op is invalid nothing is written and an "
        "error is returned. Returns the unified diff of what changed. Prefer ~anchor selectors over line numbers."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "program": {"type": "string", "description": "The CF program."},
            "dry_run": {"type": "boolean", "description": "Check and show the diff without writing."},
        },
        "required": ["program"],
    },
}


def _root() -> Workspace:
    return Workspace(os.environ.get("OUTPUT_COMPRESSION_ROOT") or os.getcwd())


def call_apply_compact(args: dict) -> dict:
    program = args.get("program")
    if not isinstance(program, str) or not program.strip():
        return _result("error: 'program' must be a non-empty string", True)
    dry = bool(args.get("dry_run"))
    try:
        ws = _root()
        plan = ws.plan(program)
        if not dry:
            ws.apply(plan)
    except (CFError, ApplyError) as e:
        return _result(f"error: {e}\nNothing was written. Fix the program or use a normal edit.", True)
    except Exception as e:
        return _result(f"error: {type(e).__name__}: {e}\nNothing was written.", True)
    changed = plan.changed
    head = ("Dry run, nothing written. Would change" if dry else "Applied. Changed") + f" {len(changed)} file(s)"
    names = ", ".join(f"{c.kind} {c.path}" for c in changed) or "none"
    diff = unified_diff(plan, MAX_DIFF_CHARS) or "(no textual change)"
    return _result(f"{head}: {names}\n{diff}", False)


def _result(text: str, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def handle(msg: dict):
    """One JSON-RPC message in, one response dict (or None for notifications) out."""
    method = msg.get("method")
    mid = msg.get("id")
    if method is None:          # a response to something we never sent
        return None
    if mid is None:             # notification (e.g. notifications/initialized)
        return None
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion")
        ver = want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": ver,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "output-compression", "version": __version__},
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [TOOL]}}
    if method == "tools/call":
        params = msg.get("params")
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "params must be an object"}}
        if params.get("name") != TOOL["name"]:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {params.get('name')!r}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": call_apply_compact(params.get("arguments") if isinstance(params.get("arguments"), dict) else {})}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}


def serve(stdin=None, stdout=None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict):
                raise ValueError("not an object")
        except ValueError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}) + "\n")
            stdout.flush()
            continue
        try:
            resp = handle(msg)
        except Exception as e:  # never die on one bad request
            resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"internal error: {type(e).__name__}: {e}"}}
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


def main() -> int:
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
