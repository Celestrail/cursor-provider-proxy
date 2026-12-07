import json
import urllib.error
import urllib.request

from _write_client_hash import load_secret

secret = load_secret().decode("utf-8")
body = json.dumps({
    "model": "openai/gpt-6.1-sol",
    "stream": True,
    "messages": [{"role": "user", "content": "Reply with exactly PROXY_OK"}],
    "max_tokens": 32,
}).encode("utf-8")
request = urllib.request.Request(
    "http://127.0.0.1:18083/v1/chat/completions",
    data=body,
    headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
)
try:
    response = urllib.request.urlopen(request, timeout=120)
except urllib.error.HTTPError as exc:
    print("STATUS", exc.code)
    print(exc.read().decode("utf-8", "replace")[:400])
    raise SystemExit
raw = response.read().decode("utf-8", "replace")
print("STATUS", response.status, "CTYPE", response.headers.get("Content-Type"))
print("BYTES", len(raw))
print("HEAD", raw[:600].replace("\n", "\\n"))
print("HAS_TEXT_DELTA", '"content"' in raw)
print("HAS_ERROR", "error" in raw.lower())
print("HAS_DONE", "[DONE]" in raw)
