"""MCP stdio server: handshake, tool list, tool calls and confirm guards (design 14 §3)."""

import io
import json

from varmistin import cli
from varmistin.ledger import Ledger
from varmistin.mcp import PROTOCOL, TOOLS, handle, serve


def make_home(tmp_path):
    home = tmp_path / "home"
    run_dir = home / "runs" / "r-1"
    run_dir.mkdir(parents=True)
    (run_dir / "result.json").write_text(json.dumps({"run_id": "r-1", "outcome": "bugs"}))
    (run_dir / "fix-prompt.md").write_text("# Fix prompt: demo\n\n## Scenario `s1`: bugs\n")
    db = Ledger(home / "ledger.db")
    db.create_run("r-1", "demo", {"head": "abc"}, "fp")
    db.finish("r-1", "bugs", run_dir / "manifest.json")
    db.close()
    return home


def test_initialize_echoes_the_protocol_and_advertises_tools(tmp_path):
    response = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": PROTOCOL}}, make_home(tmp_path))
    assert response["result"]["protocolVersion"] == PROTOCOL
    assert response["result"]["capabilities"] == {"tools": {}}
    assert response["result"]["serverInfo"]["name"] == "varmistin"


def test_tools_list_has_the_six_design_tools(tmp_path):
    response = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tmp_path)
    names = [tool["name"] for tool in response["result"]["tools"]]
    assert names == ["varmistin_verify", "varmistin_run_get", "varmistin_scenarios_list",
                     "varmistin_scenario_approve", "varmistin_handoff", "varmistin_fix_prompt"]
    assert all("inputSchema" in tool for tool in TOOLS)


def test_run_get_and_fix_prompt(tmp_path):
    home = make_home(tmp_path)
    call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "varmistin_run_get", "arguments": {"run_id": "r-1"}}}
    text = handle(call, home)["result"]["content"][0]["text"]
    assert json.loads(text)["run"]["outcome"] == "bugs"
    call["params"] = {"name": "varmistin_fix_prompt", "arguments": {"run_id": "r-1"}}
    assert "Fix prompt: demo" in handle(call, home)["result"]["content"][0]["text"]


def test_write_tools_require_confirm(tmp_path):
    home = make_home(tmp_path)
    for name, arguments in (("varmistin_scenario_approve",
                             {"run_id": "r-1", "scenario_id": "s1"}),
                            ("varmistin_handoff", {"run_id": "r-1"})):
        response = handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}}, home)
        assert response["result"]["isError"] is True
        assert "confirm: true" in response["result"]["content"][0]["text"]


def test_verify_tool_returns_the_result_json(tmp_path, monkeypatch):
    def fake_main(argv):
        print(json.dumps({"run_id": "r-42", "outcome": "passed", "argv": argv}))
        return 0

    monkeypatch.setattr(cli, "main", fake_main)
    response = handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                       "params": {"name": "varmistin_verify", "arguments": {"repo": "."}}},
                      tmp_path)
    payload = json.loads(response["result"]["content"][0]["text"])
    assert payload["run_id"] == "r-42" and payload["argv"][:3] == ["verify", "--json", "--repo"]
    assert response["result"]["isError"] is False


def test_a_bad_argument_returns_an_error_and_keeps_the_server_alive(tmp_path):
    home = make_home(tmp_path)
    for arguments in ("not-a-dict", {"run_id": {"x": 1}}, {"run_id": 42}):
        response = handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                           "params": {"name": "varmistin_run_get", "arguments": arguments}},
                          home)
        assert response["result"]["isError"] is True
    assert handle({"jsonrpc": "2.0", "id": 10, "method": "ping"}, home)["result"] == {}


def test_unknown_method_and_notifications(tmp_path):
    response = handle({"jsonrpc": "2.0", "id": 6, "method": "nope"}, tmp_path)
    assert response["error"]["code"] == -32601
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, tmp_path) is None


def test_serve_reads_lines_and_ignores_notifications(tmp_path):
    stdin = io.StringIO("\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]) + "\n")
    stdout = io.StringIO()
    assert serve(tmp_path, stdin=stdin, stdout=stdout) == 0
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [line["id"] for line in lines] == [1, 2]
    assert len(lines[1]["result"]["tools"]) == 6
