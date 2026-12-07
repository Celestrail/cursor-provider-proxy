import json
import sys

sys.path.insert(0, r"__PROXY_HOME__")
import proxy  # noqa: E402

big = ("Filler " * 20000) + "\nRepeat back exactly AGY_BIG_OK"
chatty = "Repeat back exactly AGY_SMALL_OK"

for label, prompt in (("small", chatty), ("large", big)):
    try:
        text = proxy.run_local_cli("antigravity/gemini-3.7-flash-high", prompt)
        print(label, "AGY_OK" if prompt in text else ("AGY_SMALL_OK" if "AGY_SMALL_OK" in text else "AGY_BIG_OK" if "AGY_BIG_OK" in text else "REPLIED"), "len", len(prompt))
    except Exception as exc:
        print(label, "AGY_ERROR", type(exc).__name__, str(exc)[:200])

for label, prompt in (("small", "Say CODEX_SMALL_OK"), ("large", "Filler " * 20000 + "\nSay CODEX_BIG_OK")):
    try:
        text = proxy.run_local_cli("codex/gpt-6-sol", prompt)
        hit = "CODEX_SMALL_OK" if "CODEX_SMALL_OK" in text else ("CODEX_BIG_OK" if "CODEX_BIG_OK" in text else "REPLIED")
        print(label, hit, "len", len(prompt))
    except Exception as exc:
        print(label, "CODEX_ERROR", type(exc).__name__, str(exc)[:200])

