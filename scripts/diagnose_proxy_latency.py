import json, os, subprocess, time, urllib.error, urllib.request

key = open(r"__PROXY_HOME__\agnes_client_key.txt", encoding="utf-8").read().strip()
url = "https://opencode.ai/zen/go/v1/chat/completions"
session = "agnes-latency-diagnosis-" + str(time.time_ns())

payload = {
    "model": "glm-5.3-flash",
    "messages": [{"role": "user", "content": "Reply exactly: opencode-direct-check"}],
    "max_tokens": 40,
}
request = urllib.request.Request(
    url,
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "x-opencode-session": session,
        "User-Agent": "cursor-local-provider-proxy/1.0",
    },
    method="POST",
)

started = time.time()
try:
    with urllib.request.urlopen(request, timeout=120) as response:
        body = json.loads(response.read().decode("utf-8"))
        print(json.dumps({
            "path": "direct_opencode",
            "status": response.status,
            "elapsed_s": round(time.time() - started, 2),
            "model": body.get("model"),
            "content": (body.get("choices") or [{}])[0].get("message", {}).get("content"),
        }))
except urllib.error.HTTPError as exc:
    print(json.dumps({
        "path": "direct_opencode",
        "status": exc.code,
        "elapsed_s": round(time.time() - started, 2),
        "body": json.loads(exc.read().decode("utf-8")),
    }))
except Exception as exc:
    print(json.dumps({
        "path": "direct_opencode",
        "status": -1,
        "elapsed_s": round(time.time() - started, 2),
        "error": str(exc),
    }))

# Use the same binary and execution shape as the proxy, with a short prompt.
codex_bin = os.environ.get(
    "CODEX_MCP_BIN",
    r"C:\Users\__USER__\AppData\Local\OpenAI\Codex\bin\d23520d1e41bfb24\codex.exe",
)
cmd = [
    codex_bin,
    "exec",
    "--json",
    "--ephemeral",
    "--skip-git-repo-check",
    "--color", "never",
    "--ignore-user-config",
    "--dangerously-bypass-approvals-and-sandbox",
    "-m", "gpt-6-sol",
]
process = subprocess.Popen(
    cmd,
    cwd=r"__PROXY_HOME__",
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    encoding="utf-8",
    errors="replace",
    creationflags=0x08000000,
)
process.stdin.write("Reply exactly: codex-direct-check\n")
process.stdin.flush()
process.stdin.close()
process.wait(timeout=300)
stdout_tail = (process.stdout.read() if process.stdout else "")[-500:]
stderr_tail = (process.stderr.read() if process.stderr else "")[-500:]
print(json.dumps({
    "path": "direct_codex",
    "exit_code": process.returncode,
    "stdout_tail": stdout_tail,
    "stderr_tail": stderr_tail,
}))


