import base64
import json
import urllib.request

from _write_client_hash import load_secret

secret = load_secret().decode("utf-8")
raw = urllib.request.urlopen("http://127.0.0.1:4040/api/requests/http?limit=20", timeout=10).read()
target = None
for req in json.loads(raw)["requests"]:
    if req["uri"] != "/v1/chat/completions":
        continue
    body = base64.b64decode(req["request"]["raw"]).split(b"\r\n\r\n", 1)[1]
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        continue
    print("CAPTURED", req["response"]["status_code"], payload.get("model"),
          "msgs", len(payload.get("messages") or []),
          "tools", len(payload.get("tools") or []),
          "max_tokens", payload.get("max_tokens"),
          "keys", sorted(payload.keys()))
    if target is None and str(payload.get("model")) == "qwen3.8-max":
        target = payload

if target is None:
    print("NO_QWEN_CAPTURE")
    raise SystemExit

print("EXTRA_PARAMS", {k: v for k, v in target.items() if k not in ("messages", "tools", "model")})
import proxy  # noqa: E402

translated = proxy.openai_chat_to_anthropic(target)
print("TRANSLATED_KEYS", sorted(translated.keys()))
print("TRANSLATED_MAX_TOKENS", translated.get("max_tokens"))
print("MSG_COUNT", len(translated["messages"]))
print("ROLES", [m["role"] for m in translated["messages"]][:12], "...")
print("TOOL_COUNT", len(translated.get("tools") or []))

translated["stream"] = True
request = urllib.request.Request(
    "https://opencode.ai/zen/go/v1/messages",
    data=json.dumps(translated).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {secret}",
        "x-api-key": secret,
        "x-opencode-session": "ses_debug_replay_1",
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "User-Agent": "cursor-local-provider-proxy/1.0",
    },
)
try:
    response = urllib.request.urlopen(request, timeout=180)
except urllib.error.HTTPError as exc:
    print("UPSTREAM_STATUS", exc.code)
    print(exc.read().decode("utf-8", "replace")[:500])
    raise SystemExit
print("UPSTREAM_STATUS", response.status)
types = []
for event_name, data in proxy.iter_sse(response):
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        types.append(("UNPARSED", data[:80]))
        continue
    kind = obj.get("type") or event_name
    types.append(kind)
    if kind in {"content_block_start", "message_delta", "message_stop", "error"}:
        print("EV", kind, json.dumps(obj)[:300])
print("EVENT_TYPE_COUNTS", {t: types.count(t) for t in set(types)})
