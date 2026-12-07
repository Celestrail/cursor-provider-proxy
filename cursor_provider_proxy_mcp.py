#!/usr/bin/env python3
"""Stdio MCP bridge for the local cursor-provider-proxy.

Exposes small model tools backed by the existing local proxy on 127.0.0.1:18083.
This does not expose raw Codex/Antigravity CLIs as MCP servers; it talks to the
proxy's OpenAI-compatible endpoint.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import urllib.error

PROXY_URL = os.environ.get("CURSOR_PROVIDER_PROXY_BASE_URL", "http://127.0.0.1:18083")
KEY_FILE = os.environ.get(
    "CURSOR_PROVIDER_PROXY_KEY_FILE",
    r"__PROXY_HOME__\agnes_client_key.txt",
)
TOOL_TIMEOUT_SECONDS = int(os.environ.get("CURSOR_PROVIDER_PROXY_TOOL_TIMEOUT", "900"))

TOOLS = [
    {
        "name": "proxy_chat",
        "description": "Send a prompt to the local cursor-provider-proxy and return the selected model plus reply text. The proxy routes OpenAI/6.1-sol to the best available upstream or local backend and handles OpenCode/Codex/Antigravity cooldowns.",
        "input_schema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "The prompt text to send."},
                "model": {"type": "string", "description": "Optional proxy model id. Defaults to openai/gpt-6.1-sol."},
                "system": {"type": "string", "description": "Optional system message."},
                "max_tokens": {"type": "integer", "description": "Optional maximum output tokens."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "proxy_models",
        "description": "List the local proxy's current model catalog and health status. Useful for checking available routed models without consuming generation quota.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
]


def key() -> str:
    try:
        return open(KEY_FILE, encoding="utf-8").read().strip()
    except OSError:
        return os.environ.get("CURSOR_PROVIDER_PROXY_API_KEY", "")


def request(path: str, payload: dict | None = None) -> dict:
    url = f"{PROXY_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else b""
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {key()}",
            "Content-Type": "application/json",
            "User-Agent": "agnes-cursor-proxy-mcp/1.0",
        },
        method="POST" if payload is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=TOOL_TIMEOUT_SECONDS) as resp:
            body = resp.read().decode("utf-8", "replace")
            return {"http_status": resp.status, "json": json.loads(body) if body else {}}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"raw": body}
        return {"http_status": exc.code, "json": parsed}
    except urllib.error.URLError as exc:
        return {"http_status": 599, "json": {"error": {"message": str(exc.reason if hasattr(exc, "reason") else exc)}}}


def tool_result(tool: str, args: dict) -> dict:
    if tool == "proxy_models":
        health = request("/health")
        models = request("/v1/models", {})
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {"health": health["json"], "models": models["json"]},
                        ensure_ascii=False,
                        indent=2,
                    ),
                }
            ],
            "is_error": health["http_status"] != 200,
        }
    if tool == "proxy_chat":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"content": [{"type": "text", "text": "prompt is required"}], "is_error": True}
        messages = []
        system = str(args.get("system") or "").strip()
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": str(args.get("model") or "openai/gpt-6.1-sol"),
            "messages": messages,
        }
        if args.get("max_tokens"):
            payload["max_tokens"] = int(args["max_tokens"])
        res = request("/v1/chat/completions", payload)
        data = res.get("json") or {}
        choices = data.get("choices") or []
        text = ""
        if choices and isinstance(choices, list) and isinstance(choices[0], dict):
            text = str((choices[0].get("message") or {}).get("content") or "")
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "http_status": res.get("http_status"),
                            "model": data.get("model"),
                            "id": data.get("id"),
                            "reply": text,
                            "error": data.get("error") if isinstance(data, dict) else None,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                }
            ],
            "is_error": res.get("http_status", 599) >= 400,
        }
    return {"content": [{"type": "text", "text": f"unknown tool {tool}"}], "is_error": True}


def handle(msg: dict) -> dict | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        return {
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "cursor-provider-proxy", "version": "1.0"},
            },
        }
    if method == "tools/list":
        return {"id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        return {"id": msg_id, "result": tool_result(tool, args)}
    if method == "ping":
        return {"id": msg_id, "result": {}}
    # Notifications and unknown methods need no response.
    return None


def main() -> None:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

