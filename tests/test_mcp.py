import io
import json
import os
import subprocess
import sys

from output_compression import mcp_server

PROG = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"


def call(project, args, monkeypatch):
    monkeypatch.setenv("OUTPUT_COMPRESSION_ROOT", str(project))
    resp = mcp_server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                              "params": {"name": "apply_compact", "arguments": args}})
    assert resp["id"] == 7
    return resp["result"]


def test_initialize_and_list_tools():
    r = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}})
    assert r["result"]["protocolVersion"] == "2025-06-18" and r["result"]["serverInfo"]["name"] == "output-compression"
    assert "tools" in r["result"]["capabilities"]
    r = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    (tool,) = r["result"]["tools"]
    assert tool["name"] == "apply_compact" and tool["inputSchema"]["required"] == ["program"]
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}
    assert mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "nope"})["error"]["code"] == -32601


def test_apply_compact_writes_files_and_returns_a_unified_diff(project, monkeypatch):
    res = call(project, {"program": PROG + "%new pkg/fresh.py\nFRESH = 1\n%end\n"}, monkeypatch)
    assert res["isError"] is False
    text = res["content"][0]["text"]
    assert text.startswith("Applied. Changed 2 file(s)")
    assert "--- a/pkg/util.py" in text and "-def old_name(x):" in text and "+def new_name(x):" in text
    assert "+++ b/pkg/fresh.py" in text
    assert "%rep" not in text.split("\n", 1)[1]           # the compact program is not echoed back
    assert (project / "pkg/util.py").read_text().startswith("def new_name(x):")
    assert (project / "pkg/fresh.py").read_text() == "FRESH = 1\n"


def test_dry_run_changes_nothing(project, monkeypatch):
    before = (project / "pkg/util.py").read_text()
    res = call(project, {"program": PROG, "dry_run": True}, monkeypatch)
    assert res["isError"] is False and res["content"][0]["text"].startswith("Dry run, nothing written")
    assert (project / "pkg/util.py").read_text() == before


def test_errors_are_tool_errors_and_nothing_is_written(project, monkeypatch):
    before = (project / "pkg/util.py").read_text()
    for prog in (PROG + "%new pkg/z.py\nx\n", "%rep pkg/util.py ~nope\nx\n%end\n", "%new ../evil.py\nx\n%end\n",
                 "%new /tmp/evil.py\nx\n%end\n", "", "   "):
        res = call(project, {"program": prog}, monkeypatch)
        assert res["isError"] is True and "error:" in res["content"][0]["text"]
    assert (project / "pkg/util.py").read_text() == before
    assert not (project / "pkg/z.py").exists() and not (project.parent / "evil.py").exists()
    assert call(project, {}, monkeypatch)["isError"] is True


def test_symlink_escape_is_refused(project, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / "link")
    res = call(project, {"program": "%new link/x.py\nx\n%end\n"}, monkeypatch)
    assert res["isError"] is True and list(outside.iterdir()) == []


def test_unknown_tool_is_a_protocol_error():
    r = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "other"}})
    assert r["error"]["code"] == -32602


def test_serve_loop_over_streams(project, monkeypatch):
    monkeypatch.setenv("OUTPUT_COMPRESSION_ROOT", str(project))
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "apply_compact", "arguments": {"program": PROG}}},
    ]
    out = io.StringIO()
    mcp_server.serve(io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n\nnot json\n"), out)
    lines = [json.loads(l) for l in out.getvalue().splitlines()]
    assert [l.get("id") for l in lines] == [1, 2, None]
    assert lines[0]["result"]["protocolVersion"] == "2024-11-05"
    assert "+def new_name(x):" in lines[1]["result"]["content"][0]["text"]
    assert lines[2]["error"]["code"] == -32700


def test_real_stdio_process(project):
    env = {**os.environ, "OUTPUT_COMPRESSION_ROOT": str(project)}
    req = "\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "apply_compact", "arguments": {"program": PROG}}},
    ]) + "\n"
    r = subprocess.run([sys.executable, "-m", "output_compression.mcp_server"], input=req, capture_output=True,
                       text=True, env=env, timeout=30)
    assert r.returncode == 0
    ids = [json.loads(l)["id"] for l in r.stdout.splitlines()]
    assert ids == [1, 2]
    assert (project / "pkg/util.py").read_text().startswith("def new_name(x):")
