import json
import sqlite3

DB = r"C:\Users\__USER__\AppData\Roaming\Cursor\User\globalStorage\state.vscdb"
KEY = "src.vs.platform.reactivestorage.browser.reactiveStorageServiceImpl.persistentStorage.applicationUser"

# Pulled from https://openlimits.app/v1/models and https://opencode.ai/zen/go/v1/models on 2026-10-12.
OPENLIMITS = [
    "anthropic/claude-opus-5.5", "anthropic/claude-opus-5", "anthropic/claude-sonnet-5",
    "anthropic/claude-haiku-4.5", "anthropic/fable-5",
    "openai/gpt-6.1-sol", "openai/gpt-6-sol", "openai/gpt-6-astra", "openai/gpt-6-luna",
    "z-ai/glm-5.3", "z-ai/glm-5.3-flash", "z-ai/glm-5.2", "z-ai/glm-5-turbo",
    "minimax/minimax-m3", "deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-flash",
]
OPENCODE = [
    "deepseek-v4-flash", "deepseek-v4-flash-vision-exp", "deepseek-flash", "deepseek-v4.1-flash",
    "deepseek-v4-pro", "glm-5.1", "glm-5.2", "glm-5.3", "grok-4.6", "grok-4.7",
    "muse-spark-1.2-contributor", "muse-spark-1.3-contributor", "glm-5.3-flash", "omen-alpha",
    "gpt-5.6-luna", "gpt-6-luna", "claude-haiku-5-5", "hy3", "hy4-preview", "kimi-k2.6",
    "kimi-k2.7-code", "kimi-k3", "mimo-v2.5", "mimo-v2.6-flash", "mimo-v2.5-pro", "mimo-v2.6-pro",
    "minimax-m2.5", "minimax-m2.7", "minimax-m3", "space-bunny", "longcat-2.0",
    "longcat-2.5-preview-free", "step-5-preview-free", "qwen3.6-plus", "qwen3.7-max",
    "qwen3.8-max", "qwen3.8-flash", "qwen3.7-plus",
]
LOCAL = [
    "antigravity/gemini-3.8-flash-high",
    "antigravity/gemini-3.7-flash-high",
    "antigravity/gemini-3.1-pro-high",
    "antigravity/gemini-3.6-flash-high",
    "antigravity/claude-sonnet-4-6",
    "google/gemini-3.8-flash",
    "google/gemini-3.7-flash",
    "google/gemini-3.1-pro",
    "google/gemini-3.6-flash",
    "google/gemini-2.5-flash",
    "google/gemini-1.5-pro",
    "google/gemini-1.5-flash",
    "codex/gpt-6-sol",
    "codex/gpt-6-luna",
    "codex/gpt-5.6-luna",
]
for model in LOCAL:
    print("LOCAL", model)

models, seen = [], set()
for _, ids in [("openlimits", OPENLIMITS), ("opencode", OPENCODE), ("local", LOCAL)]:
    for model in ids:
        if model not in seen:
            seen.add(model)
            models.append(model)

con = sqlite3.connect(DB, timeout=10)
raw = con.execute("SELECT value FROM ItemTable WHERE key = ?", (KEY,)).fetchone()[0]
data = json.loads(raw)
settings = data.get("aiSettings") or {}
old = list(settings.get("userAddedModels") or [])
kept = [model for model in old if model not in seen]
settings["userAddedModels"] = models + kept
data["aiSettings"] = settings
con.execute(
    "UPDATE ItemTable SET value = ? WHERE key = ?",
    (json.dumps(data, ensure_ascii=False, separators=(",", ":")), KEY),
)
con.commit()
check = json.loads(con.execute("SELECT value FROM ItemTable WHERE key = ?", (KEY,)).fetchone()[0])
written = (check.get("aiSettings") or {}).get("userAddedModels") or []
con.close()

print("WAS", len(old), "NOW", len(written))
print("NON_CATALOG_KEPT", kept)
print("REMOVED", [model for model in old if model not in written])
print("BASE_URL", check.get("openAIBaseUrl"))
print("USE_KEY", check.get("useOpenAIKey"))
print("ADDED", [model for model in written if model not in old])

