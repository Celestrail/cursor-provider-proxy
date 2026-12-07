# cursor-provider-proxy

Local AI-API proxy ("hotpot") that fronts the Cursor / Antigravity (`agy`)
and Codex CLI provider clients with a **stable OpenAI-compatible endpoint**
(`http://127.0.0.1:18083/v1`), exposed over a fixed ngrok tunnel. A
hot-potato supervisor swaps backend generations (ports 18084/18085) with
zero downtime, so a running Agnes / Cursor / OpenCode session never sees the
listener restart.

> **For the community:** the interesting part is `proxy.py` — a
> single-file OpenAI-compatible router that translates between the
> OpenCode / OpenLimits / Anthropic / OpenAI chat formats, adds the
> `x-opencode-session` header the Go catalog requires, and falls back to
> local CLI backends (agy, codex) with per-provider usage-limit cooldowns.
> `hotpot.py` is the zero-downtime supervisor pattern (start the next
> generation, health-gate it, atomically flip the live pointer, retire the
> old process). Reuse freely — [MIT license](LICENSE).

## Layout

- `proxy.py` — the server (OpenAI-compatible `/v1/*`, format translation,
  local-CLI fallback, cooldowns). ~67 KB, no third-party deps (stdlib only).
- `hotpot.py` — hot-potato supervisor: stable frontend on 18083, two
  backend generations on 18084/18085, `run` / `health` / `swap` / `stop`.
- `cursor_provider_proxy_mcp.py` — stdio MCP bridge exposing
  `proxy_chat` + `proxy_models` tools backed by the local proxy.
- `watch_proxy.py` / `restart.ps1` / `launch_18084.ps1` /
  `start_detached.ps1` — watchdog & launch helpers (Windows).
- `scripts/` — model listing, latency diagnosis, route auditing,
  OpenCode/Anthropic replay, OpenCode model sync into Cursor.
- `tools/start_ai_api_proxy.ps1` — one-shot starter (proxy + ngrok + health).

## Placeholders (restore before running)

```
__PROXY_HOME__     your `<user>/.codex/local-proxies/cursor-provider-proxy` dir
__NGROK_TUNNEL__   your reserved ngrok free URL
__PC_NAME__        Windows PC name
```

The live `proxy.py` requires `agnes_client_key.txt` (provider API key) and
`client-key.sha256` in `__PROXY_HOME__` — **both intentionally NOT included.**
The scripts that need the key read it from Cursor's local store at runtime
(`_write_client_hash.py` shows how) rather than from a committed file.

## Quick start

```bash
# 1. drop agnes_client_key.txt + client-key.sha256 into __PROXY_HOME__
# 2. start the server (foreground):
python proxy.py
# 3. or supervised + tunneld:
python hotpot.py run
```

Then point any OpenAI-compatible client at `http://127.0.0.1:18083/v1`.

## License

MIT — see [LICENSE](LICENSE).
