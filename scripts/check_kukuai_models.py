import urllib.request, json

key = open(r"__PROXY_HOME__\agnes_client_key.txt").read().strip()
req = urllib.request.Request("http://127.0.0.1:18083/v1/models", headers={"Authorization": f"Bearer {key}"})
r = urllib.request.urlopen(req, timeout=30)
d = json.loads(r.read())
all_ids = [m["id"] for m in d["data"]]
kukuai = [m["id"] for m in d["data"] if m["owned_by"] == "kukuai"]
print(f"Total models: {len(all_ids)}")
print(f"kukuai models: {len(kukuai)}")
print(f"Sample kukuai: {kukuai[:8]}")
print(f"Has kukuai/gpt-6.1-sol: {'kukuai/gpt-6.1-sol' in all_ids}")
print(f"Has kukuai/gpt-6.2-sol: {'kukuai/gpt-6.2-sol' in all_ids}")

