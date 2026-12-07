import json
import sqlite3

path = r"C:\Users\__USER__\AppData\Roaming\Cursor\User\globalStorage\state.vscdb"
key = "src.vs.platform.reactivestorage.browser.reactiveStorageServiceImpl.persistentStorage.applicationUser"
con = sqlite3.connect(path, timeout=5)
raw = con.execute("SELECT value FROM ItemTable WHERE key = ?", (key,)).fetchone()[0]
con.close()
data = json.loads(raw)
for name in ("availableAPIKeyModels", "aiSettings.userAddedModels", "aiSettings.modelOverrideEnabled",
             "aiSettings.modelOverrideDisabled"):
    print(name, type(data.get(name)).__name__)
    value = data.get(name)
    if isinstance(value, list):
        print("  LEN", len(value))
        print("  ITEMS", value[:40])
settings = data.get("aiSettings") or {}
if isinstance(settings, dict):
    print("AISETTINGS_KEYS", sorted(settings.keys()))
    print("userAddedModels", settings.get("userAddedModels"))
print("openAIBaseUrl", data.get("openAIBaseUrl"))
print("useOpenAIKey", data.get("useOpenAIKey"))

