import urllib.request, json

key = open(r"__PROXY_HOME__\agnes_client_key.txt").read().strip()
url = "http://127.0.0.1:18083/v1/models"
req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
r = urllib.request.urlopen(req, timeout=15)
d = json.loads(r.read())

print(f"Total models available: {len(d.get('data', []))}\n")

# Show all models containing '6' (GPT-6.x series and others)
print("=== Models with '6' in ID ===")
models_6 = [m for m in d['data'] if '6' in m['id']]
for m in sorted(models_6, key=lambda x: x['id']):
    print(f"  {m['id']:40} (owned_by: {m.get('owned_by','?')})")

# Specifically check for gpt-6.2 or higher
print("\n=== Checking for GPT-6.2+ ===")
has_62 = any('gpt-6.2' in m['id'].lower() or 'gpt-62' in m['id'].lower() for m in d['data'])
print(f"Has gpt-6.2: {'YES' if has_62 else 'NO'}")

# Show gpt models only
print("\n=== All GPT Models ===")
gpt_models = [m for m in d['data'] if 'gpt' in m['id'].lower()]
for m in sorted(gpt_models, key=lambda x: x['id']):
    print(f"  {m['id']}")

