import re
from collections import Counter

lines = open("debug.log", encoding="utf-8").read().splitlines()
turns = []
current = None
for line in lines:
    if line.startswith("=== REQUEST"):
        if current:
            turns.append(current)
        current = {"header": line, "events": Counter(), "stop": None, "text_chars": 0}
    elif current is not None and line.startswith("UPSTREAM_EVENT"):
        name = ""
        m = re.search(r"name=(\S+)", line)
        if m:
            name = m.group(1)
        current["events"][name] += 1
        if "text_delta" in line:
            tm = re.search(r'"text":"((?:[^"\\]|\\.)*)"', line)
            if tm:
                current["text_chars"] += len(tm.group(1))
        if "thinking_delta" in line:
            current["events"]["thinking_delta"] += 1
        if "signature_delta" in line:
            current["events"]["signature_delta"] += 1
        if '"stop_reason"' in line:
            sm = re.search(r'"stop_reason":"?([a-z_]+)"?', line)
            if sm:
                current["stop"] = sm.group(1)
if current:
    turns.append(current)

print("TOTAL_TURNS", len(turns))
for i, t in enumerate(turns):
    ev = t["events"]
    print(f"[{i}] {t['header'].replace('=== REQUEST ', '').replace(' ===', '')}")
    print(f"    stop={t['stop']} text_chars={t['text_chars']} text_delta={ev.get('content_block_delta',0)} "
          f"thinking={ev.get('thinking_delta',0)} tool_start={ev.get('content_block_start',0)} "
          f"msg_delta={ev.get('message_delta',0)} msg_stop={ev.get('message_stop',0)}")
    blank = t["text_chars"] == 0 and ev.get("thinking_delta", 0) == 0
    thinking_only = t["text_chars"] == 0 and ev.get("thinking_delta", 0) > 0
    print(f"    VERDICT {'BLANK_NO_THINKING' if blank else 'THINKING_ONLY_NO_TEXT' if thinking_only else 'HAS_TEXT'}")
