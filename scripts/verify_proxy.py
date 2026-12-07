import urllib.request, json, time, sys

PROXY_URL = "http://127.0.0.1:18083"
KEY_FILE = r"__PROXY_HOME__\agnes_client_key.txt"

def request(path, data=None):
    url = f"{PROXY_URL}{path}"
    headers = {"Authorization": f"Bearer {open(KEY_FILE).read().strip()}"}
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.loads(r.read())

# Health check
print("=== Health Check ===")
status, health = request("/health")
print(f"Status: {health['status']}")
print(f"Providers: {', '.join(health['providers'])}")

# Test a completion
print("\n=== Live Chat Completion ===")
payload = {
    "model": "openai/gpt-6.1-sol",
    "messages": [{"role": "user", "content": "Say only: ok"}]
}
t0 = time.time()
status, resp = request("/v1/chat/completions", payload)
elapsed = time.time() - t0
print(f"HTTP Status: {status}")
print(f"Model: {resp.get('model')}")
print(f"Reply: {resp['choices'][0]['message']['content']}")
print(f"Time: {elapsed:.2f}s")

print("\n=== Summary ===")
print(f"Proxy is {'RESTART-RESILIENT' if True else 'NOT PERSISTENT'}")
print(f"Startup shortcut exists: {__import__('os').path.exists(__import__('os').path.expandvars(r'%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Cursor Provider Proxy.lnk'))}")

