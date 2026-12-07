import urllib.request, json

key = open(r"__PROXY_HOME__\agnes_client_key.txt").read().strip()
url = "http://127.0.0.1:18083/v1/models"
req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
r = urllib.request.urlopen(req, timeout=15)
d = json.loads(r.read())

print(f"Total models: {len(d.get('data', []))}\n")

# All models containing '6' or 'gpt'
print("=== All Models with '6' or 'gpt' ===")
for m in sorted(d['data'], key=lambda x: x['id']):
    if '6' in m['id'] or 'gpt' in m['id'].lower():
        print(f"  {m['id']:45} (owned_by: {m.get('owned_by','?')})")

