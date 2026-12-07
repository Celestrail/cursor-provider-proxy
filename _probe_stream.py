import json
import urllib.request

from _write_client_hash import load_secret

secret = load_secret().decode("utf-8")
body = json.dumps({
    "model": "qwen3.8-max",
    "stream": True,
    "stream_options": {"include_usage": True},
    "messages": [{"role": "system", "content": "You are terse."},
                 {"role": "user", "content": "Say PROXY_OK and nothing else."}],
}).encode("utf-8")
request = urllib.request.Request(
    "http://127.0.0.1:18083/v1/chat/completions",
    data=body,
    headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json",
             "Accept": "text/event-stream"},
)
response = urllib.request.urlopen(request, timeout=90)
raw = response.read().decode("utf-8", "replace")
print("STATUS", response.status, "BYTES", len(raw))
events = []
for line in raw.splitlines():
    if line.startswith("data:"):
        events.append(line[5:].strip())
print("EVENT_COUNT", len(events))
for ev in events[:14]:
    print("EV", ev[:220])
