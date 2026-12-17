"""Minimal MCP stdio server: newline-delimited JSON-RPC 2.0, tools only, no dependencies.

The official Python SDK would pull in pydantic and friends; WSL has bare python3, so
this implements the small, stable part of the spec the game bridge needs:

    initialize, notifications/initialized, ping, tools/list, tools/call

Anything else answers -32601.  Logs must never go to stdout (that is the transport):
pass a `log` callable, it defaults to stderr.
"""
from __future__ import annotations

import json
import sys
import traceback

PROTOCOL_VERSION = "2024-11-05"


class ToolError(Exception):
    """Tool-level failure: reported as a tool result with isError, not a JSON-RPC error."""


class Tool:
    def __init__(self, name, description, input_schema, handler):
        self.name = name
        self.description = description
        self.input_schema = input_schema or {"type": "object", "additionalProperties": True}
        self.handler = handler

    def descriptor(self):
        return {"name": self.name, "description": self.description,
                "inputSchema": self.input_schema}


class McpServer:
    def __init__(self, name, version, instructions="", log=None):
        self.name = name
        self.version = version
        self.instructions = instructions
        self.tools = {}
        self._log = log or (lambda msg: print(f"[{name}] {msg}", file=sys.stderr, flush=True))

    def log(self, msg):
        self._log(msg)

    def add_tool(self, name, description, schema, handler):
        if name in self.tools:
            raise ValueError(f"duplicate tool {name}")
        self.tools[name] = Tool(name, description, schema, handler)

    def _send(self, msg):
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def _result(self, mid, result):
        self._send({"jsonrpc": "2.0", "id": mid, "result": result})

    def _error(self, mid, code, message):
        self._send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})

    def serve(self, stdin=None):
        stdin = stdin or sys.stdin
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self._error(None, -32700, "parse error")
                continue
            if isinstance(msg, list):
                self._error(None, -32600, "batch requests are not supported")
                continue
            try:
                self._dispatch(msg)
            except Exception:
                self.log("dispatch crashed:\n" + traceback.format_exc())
                if msg.get("id") is not None:
                    self._error(msg["id"], -32603, "internal error")

    def _dispatch(self, msg):
        method = msg.get("method")
        mid = msg.get("id")
        params = msg.get("params") or {}
        is_notification = "id" not in msg

        if method == "initialize":
            self._result(mid, {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
                "instructions": self.instructions,
            })
            return
        if is_notification:
            return  # notifications/initialized, notifications/cancelled, ...
        if method == "ping":
            self._result(mid, {})
        elif method == "tools/list":
            self._result(mid, {"tools": [t.descriptor() for t in self.tools.values()]})
        elif method == "tools/call":
            self._call_tool(mid, params)
        else:
            self._error(mid, -32601, f"method not found: {method}")

    def _call_tool(self, mid, params):
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            self._error(mid, -32602, "arguments must be an object")
            return
        tool = self.tools.get(name)
        if tool is None:
            self._error(mid, -32602, f"unknown tool: {name}")
            return
        try:
            out = tool.handler(args)
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=2)
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        except ToolError as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:
            self.log(f"tool {name} crashed: {e!r}")
            result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                      "isError": True}
        self._result(mid, result)
