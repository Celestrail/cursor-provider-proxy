import base64
import json
import urllib.request

raw = urllib.request.urlopen("http://127.0.0.1:4040/api/requests/http?limit=100", timeout=15).read()
records = json.loads(raw)["requests"]
targets = []
for req in records:
    if not req["uri"].startswith("/v1/"):
        continue
    body = base64.b64decode(req["request"]["raw"]).split(b"\r\n\r\n", 1)[1]
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        continue
    targets.append((req, payload))

print("V1_COUNT", len(targets))
for req, payload in targets[:10]:
    print("-", req["response"]["status_code"], payload.get("model"),
          "msgs", len(payload.get("messages") or []),
          "tools", len(payload.get("tools") or []),
          "max_tokens", payload.get("max_tokens"))

if targets:
    req, payload = targets[0]
    path = r"__PROXY_HOME__\last_request.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    print("SAVED", payload.get("model"), "msgs", len(payload.get("messages") or []))
    extra = {k: v for k, v in payload.items() if k not in ("messages", "tools")}
    print("EXTRA", json.dumps(extra)[:400])
    resp = base64.b64decode(req["response"]["raw"])
    parts = resp.split(b"\r\n\r\n", 1)
    print("RESP_HEADERS", parts[0].decode("utf-8", "replace")[:200].replace("\r\n", " | "))
    print("RESP_BODY_LEN", len(parts[1]) if len(parts) > 1 else 0)
    print("RESP_BODY_HEAD", (parts[1][:400].decode("utf-8", "replace") if len(parts) > 1 else ""))

