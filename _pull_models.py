import json
import urllib.request

for url in ("https://opencode.ai/zen/go/v1/models", "https://openlimits.app/v1/models"):
    raw = urllib.request.urlopen(url, timeout=30).read().decode("utf-8")
    data = json.loads(raw)
    print(url)
    print(" COUNT", len(data.get("data", [])))
    print(" IDS", [item["id"] for item in data.get("data", [])])
