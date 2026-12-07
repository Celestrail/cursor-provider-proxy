import json
import urllib.request

from _write_client_hash import load_secret

secret = load_secret().decode("utf-8")
tools = [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]
body = json.dumps({
    "model": "qwen3.8-max",
    "stream": True,
    "stream_options": {"include_usage": True},
    "messages": [
        {"role": "system", "content": "You are a coding agent. Use tools when needed."},
        {"role": "user", "content": [{"type": "text", "text": "Read C:\\a.txt then tell me its first line."}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_abc123", "type": "function",
             "function": {"name": "read_file", "arguments": "{\"path\":\"C:\\\\a.txt\"}"}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "call_abc123", "content": "hello world"},
        {"role": "user", "content": [{"type": "text", "text": "Continue."}]},
    ],
    "tools": tools,
}).encode("utf-8")
request = urllib.request.Request(
    "http://127.0.0.1:18083/v1/chat/completions",
    data=body,
    headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
)
response = urllib.request.urlopen(request, timeout=120)
raw = response.read().decode("utf-8", "replace")
events = [ln[5:].strip() for ln in raw.splitlines() if ln.startswith("data:")]
print("STATUS", response.status, "EVENTS", len(events), "BYTES", len(raw))
for ev in events[:20]:
    print("EV", ev[:300])
