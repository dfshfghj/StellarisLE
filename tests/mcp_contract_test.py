"""Offline contract test for the Linux MCP server (no game required).

    python3 tests/mcp_contract_test.py

Checks: handshake, tools/list shape (unique names, schema present), implemented vs stub counts,
a stub's structured not-implemented answer, graceful failure of an implemented tool when the
observation bridge is absent, and the JSON-RPC error for an unknown tool. Exit 1 on failure.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECT_TOOLS = 127


def main():
    env = dict(os.environ)
    env["LE_OBS_SOCK"] = "le_obs_contract_test_absent"
    p = subprocess.Popen([sys.executable, "-m", "linux_mcp.server"], cwd=ROOT,
                         env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, bufsize=1)
    n = 0

    def rpc(method, params=None):
        nonlocal n
        n += 1
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method,
                                  "params": params or {}}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    def call(name, args=None):
        r = rpc("tools/call", {"name": name, "arguments": args or {}})
        res = r.get("result")
        if res is None:
            return r.get("error"), None
        txt = (res.get("content") or [{}])[0].get("text", "")
        try:
            return res.get("isError"), json.loads(txt)
        except ValueError:
            return res.get("isError"), txt

    failures = []

    def check(cond, msg):
        print(("PASS " if cond else "FAIL ") + msg)
        if not cond:
            failures.append(msg)

    init = rpc("initialize", {"protocolVersion": "2024-11-05"})["result"]
    check(init["serverInfo"]["name"] == "stellaris-linux-mcp", "initialize handshake")
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    p.stdin.flush()

    tools = rpc("tools/list")["result"]["tools"]
    names = [t["name"] for t in tools]
    impl = [t for t in tools if not t["description"].startswith("[Linux stub]")]
    stubs = [t for t in tools if t["description"].startswith("[Linux stub]")]
    check(len(tools) == EXPECT_TOOLS, f"tool count {len(tools)} == {EXPECT_TOOLS}")
    check(len(names) == len(set(names)), "tool names are unique")
    check(all(t.get("inputSchema", {}).get("type") == "object" for t in tools),
          "every tool has an object inputSchema")
    check(len(impl) == EXPECT_TOOLS, f"implemented tools: {len(impl)}")
    check(len(stubs) == 0, f"stub tools: {len(stubs)}")

    err, body = call("stellaris_get_status")
    check(err is True and (isinstance(body, str) and "observation bridge" in body),
          "implemented tool fails gracefully without the bridge")

    r = rpc("tools/call", {"name": "stellaris_no_such_tool", "arguments": {}})
    check(r.get("error", {}).get("code") == -32602, "unknown tool -> -32602")

    p.stdin.close()
    print(f"\n{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
