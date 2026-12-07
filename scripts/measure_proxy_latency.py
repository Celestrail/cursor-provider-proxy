import json, time, urllib.request, urllib.error

key = open(r"__PROXY_HOME__\agnes_client_key.txt", encoding="utf-8").read().strip()

def call(url, payload, headers=None):
    t = time.time()
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers or {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            body = json.loads(response.read().decode("utf-8"))
            return {
                "status": response.status,
                "elapsed_s": round(time.time() - t, 2),
                "model": body.get("model"),
                "content": (body.get("choices") or [{}])[0].get("message", {}).get("content"),
            }
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "elapsed_s": round(time.time() - t, 2), "error": json.loads(exc.read().decode("utf-8"))}

short = [
    {"role": "user", "content": "Reply exactly: latency-check-ok"}
]
payload_short = {"model": "glm-5.3-flash", "messages": short, "max_tokens": 16}
print("OPENCODE_SHORT", json.dumps(call("http://127.0.0.1:18083/v1/chat/completions", payload_short)))

medium_text = (
    "Explain, in 120-160 words, the practical tradeoff between a local Python proxy "
    "that translates OpenAI chat requests to OpenCode and a direct Agnes provider "
    "configuration. Keep it concise and practical."
)
payload_medium = {"model": "glm-5.3-flash", "messages": [{"role": "user", "content": medium_text}], "max_tokens": 350}
print("OPENCODE_MEDIUM", json.dumps(call("http://127.0.0.1:18083/v1/chat/completions", payload_medium)))

payload_codex = {"model": "codex/gpt-6-sol", "messages": [{"role": "user", "content": "Reply exactly: codex-latency-check-ok"}], "max_tokens": 40}
print("CODEX_SHORT", json.dumps(call("http://127.0.0.1:18083/v1/chat/completions", payload_codex)))

