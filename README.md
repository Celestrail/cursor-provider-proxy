# cursor-provider-proxy

Local AI-API proxy ("hotpot") that fronts the Cursor/Antigravity (agy) and
Codex CLI provider clients with a stable OpenAI-compatible endpoint
(http://127.0.0.1:18083/v1), exposed over a fixed ngrok tunnel. A hot-potato
supervisor swaps backend generations (18084/18085) with zero downtime.

## Placeholders (restore before running)
  __PROXY_HOME__     your `<user>/.codex/local-proxies/cursor-provider-proxy` dir
  __NGROK_TUNNEL__   your reserved ngrok free URL
  __PC_NAME__        Windows PC name

The live `proxy.py` requires `agnes_client_key.txt` (provider API key) and
`client-key.sha256` in __PROXY_HOME__ - both intentionally NOT included.
