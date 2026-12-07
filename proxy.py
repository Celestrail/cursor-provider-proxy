#!/usr/bin/env python3
"""Local OpenAI-compatible proxy for OpenCode Go and local CLI models.

The proxy adds OpenCode's required x-opencode-session header and translates
between the supported API formats. OpenLimits is disabled.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HOST = "::"
PORT = int(os.environ.get("CURSOR_PROVIDER_PROXY_PORT", "18083"))
OPENCODE_BASE = os.environ.get("OPENCODE_GO_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip("/")
USER_AGENT = "cursor-local-provider-proxy/1.0"

# Endpoint map verified against https://opencode.ai/docs/go/ (Endpoints table)
# and https://opencode.ai/zen/go/v1/models on 2026-10-12.
CHAT_MODELS = {
    "glm-5.3-flash", "glm-5.3", "glm-5.2", "glm-5.1", "kimi-k3", "kimi-k2.7-code", "kimi-k2.6",
    "longcat-2.0", "longcat-2.5-preview-free", "step-5-preview-free",
    "deepseek-v4.1-flash", "deepseek-v4-pro", "deepseek-v4-flash", "deepseek-flash",
    "deepseek-v4-flash-vision-exp", "mimo-v2.6-flash", "mimo-v2.6-pro",
    "mimo-v2.5", "mimo-v2.5-pro", "hy4-preview", "hy3", "space-bunny", "omen-alpha",
}
RESPONSES_MODELS = {
    "grok-4.7", "grok-4.6", "gpt-6-luna", "gpt-5.6-luna",
    "muse-spark-1.3-contributor", "muse-spark-1.2-contributor",
}
MESSAGES_MODELS = {
    "claude-haiku-5-5", "minimax-m3", "minimax-m2.7", "minimax-m2.5",
    "qwen3.8-max", "qwen3.8-flash", "qwen3.7-plus", "qwen3.7-max", "qwen3.6-plus",
}
OPENCODE_MODELS = CHAT_MODELS | RESPONSES_MODELS | MESSAGES_MODELS

DISABLED_PREFIXES = ("openlimits/", "ol/", "z-ai/", "minimax/", "deepseek/")
# OpenAI model IDs are no longer OpenLimits-only. Prefer OpenCode when an
# OpenCode-hosted OpenAI ID exists, otherwise route to the local Codex CLI.
OPENAI_OPECODE_PREFERRED = {
    "gpt-6-luna": "gpt-6-luna",
}
OPENAI_CODEX_FALLBACKS = {
    "gpt-6-luna": "codex/gpt-6-luna",
}
OPENAI_BARE_ALIASES = {
    "gpt-6.1-sol": "gpt-6-luna",
    "gpt-6-sol": "gpt-6-luna",
    "gpt-6-luna": "gpt-6-luna",
    "gpt-6-astra": "gpt-6-luna",
}

OPENCODE_USAGE_LIMIT_UNTIL_FILE = Path(__file__).with_name("opencode-usage-limit.json")
OPENCODE_USAGE_LIMIT_UNTIL = 0.0
OPENCODE_USAGE_LIMIT_SECONDS = 7 * 24 * 3600
OPENCODE_PRIORITY = [
    "glm-5.3-flash",
    "deepseek-v4-flash",
    "mimo-v2.6-flash",
    "longcat-2.5-preview-free",
    "step-5-preview-free",
]


def load_opencode_usage_limit() -> None:
    global OPENCODE_USAGE_LIMIT_UNTIL
    try:
        if OPENCODE_USAGE_LIMIT_UNTIL_FILE.exists():
            data = json.loads(OPENCODE_USAGE_LIMIT_UNTIL_FILE.read_text(encoding="utf-8"))
            OPENCODE_USAGE_LIMIT_UNTIL = float(data.get("until", 0.0))
    except Exception:
        pass


def set_opencode_usage_limit(seconds: int | None = None) -> None:
    global OPENCODE_USAGE_LIMIT_UNTIL
    OPENCODE_USAGE_LIMIT_UNTIL = time.time() + (seconds or OPENCODE_USAGE_LIMIT_SECONDS)
    try:
        OPENCODE_USAGE_LIMIT_UNTIL_FILE.write_text(json.dumps({
            "until": OPENCODE_USAGE_LIMIT_UNTIL,
            "reason": "GoUsageLimitError",
        }), encoding="utf-8")
        print(f"[cursor-provider-proxy] OpenCode Go usage limit exceeded; deprioritizing OpenCode for {seconds or OPENCODE_USAGE_LIMIT_SECONDS}s", flush=True)
    except OSError:
        pass


def is_opencode_usage_limited() -> bool:
    global OPENCODE_USAGE_LIMIT_UNTIL
    load_opencode_usage_limit()
    return time.time() < OPENCODE_USAGE_LIMIT_UNTIL


def opencode_chain_for_openai(model: str) -> list[str]:
    # When OpenCode Go is on its weekly limit, the whole provider is dead.
    # Skip every OpenCode model and go straight to local CLI.
    chain: list[str] = []
    for m in LOCAL_FRONTIER_MODELS:
        chain.append(m)
    for m in LOCAL_FALLBACK_MODELS:
        if m not in chain:
            chain.append(m)
    return chain


def refresh_opencode_registry() -> int:
    """Merge the live Go catalog into the endpoint sets. Returns total models."""
    global OPENCODE_MODELS
    try:
        request = Request(OPENCODE_BASE + "/models", headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        })
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, HTTPError, URLError, json.JSONDecodeError, KeyError):
        return len(OPENCODE_MODELS)
    total = 0
    for item in payload.get("data", []):
        model = item.get("id")
        if not isinstance(model, str):
            continue
        total += 1
        if model in OPENCODE_MODELS:
            continue
        # Undocumented models: classify by family using the documented patterns.
        if model.startswith(("qwen", "claude", "minimax")):
            MESSAGES_MODELS.add(model)
        elif model.startswith(("grok", "gpt-", "muse-spark")):
            RESPONSES_MODELS.add(model)
        else:
            CHAT_MODELS.add(model)
    OPENCODE_MODELS = CHAT_MODELS | RESPONSES_MODELS | MESSAGES_MODELS
    return total


def windows_user_env(name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
        return str(value).strip()
    except OSError:
        return ""


def client_key_hash() -> str:
    path = Path(__file__).with_name("client-key.sha256")
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def session_id(body: bytes) -> str:
    seed = body[:8192]
    try:
        payload = json.loads(body.decode("utf-8"))
        # Stable per-conversation seed: the full messages/input array, not
        # messages[0].content. Re-seeding on first user content would bust
        # OpenCode routing/prompt cache every time the conversation grows.
        seed = json.dumps(payload.get("messages") or payload.get("input") or [], ensure_ascii=False).encode("utf-8")
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
        pass
    return "ses_" + hashlib.sha256(seed).hexdigest()[:32]


def model_id(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ""
    model = payload.get("model", "")
    return model.strip() if isinstance(model, str) else ""


LOCAL_CLI = {
    "antigravity/gemini-3.8-flash-high": ("agy", "gemini-3.8-flash-high"),
    "antigravity/claude-opus-4-6": ("agy", "claude-opus-4-6-thinking"),
    "antigravity/claude-opus-4-6-thinking": ("agy", "claude-opus-4-6-thinking"),
    "antigravity/claude-sonnet-4-6": ("agy", "claude-sonnet-4-6"),
    "antigravity/gpt-oss-120b": ("agy", "gpt-oss-120b-medium"),
    "antigravity/gemini-3.7-flash-high": ("agy", "gemini-3.8-flash-high"),
    "antigravity/gemini-3.1-pro-high": ("agy", "gemini-3.8-flash-high"),
    "antigravity/gemini-3.6-flash-high": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-3.8-flash": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-3.7-flash": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-3.1-pro": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-3.6-flash": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-2.5-flash": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-1.5-pro": ("agy", "gemini-3.8-flash-high"),
    "google/gemini-1.5-flash": ("agy", "gemini-3.8-flash-high"),
    "gemini-3.8-flash": ("agy", "gemini-3.8-flash-high"),
    "gemini-3.7-flash": ("agy", "gemini-3.8-flash-high"),
    "gemini-3.1-pro": ("agy", "gemini-3.8-flash-high"),
    "gemini-3.6-flash": ("agy", "gemini-3.8-flash-high"),
    "gemini-2.5-flash": ("agy", "gemini-3.8-flash-high"),
    "gemini-1.5-pro": ("agy", "gemini-3.8-flash-high"),
    "gemini-1.5-flash": ("agy", "gemini-3.8-flash-high"),
    "codex/gpt-6-sol": ("codex", "gpt-6-sol"),
    "codex/gpt-6-luna": ("codex", "gpt-6-luna"),
    "codex/gpt-5.6-luna": ("codex", "gpt-5.6-luna"),
}
AGY_BIN = os.environ.get("AGY_BIN", r"J:\Users\__USER__\AppData\Local\agy\bin\agy.exe")
AGY_COOLDOWN_FILE = Path(__file__).with_name("agy-cooldown.json")
AGY_COOLDOWN_UNTIL = 0.0
AGY_COOLDOWN_SECONDS = 4 * 3600  # Antigravity resets every 4h
CODEX_BIN = os.environ.get(
    "CODEX_MCP_BIN",
    r"J:\Users\__USER__\.codex\local-mcp\second-chatgpt-pro\node_modules\@openai\codex\vendor\x86_64-pc-windows-msvc\bin\codex.exe",
)
LOCAL_CWD = os.environ.get("CODEX_MCP_CWD", r"J:\Users\__USER__\Documents\novel writing")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

COOLDOWN_FILE = Path(__file__).with_name("codex-cooldown.json")
CODEX_COOLDOWN_UNTIL = 0.0


def load_codex_cooldown() -> None:
    global CODEX_COOLDOWN_UNTIL
    try:
        if COOLDOWN_FILE.exists():
            data = json.loads(COOLDOWN_FILE.read_text(encoding="utf-8"))
            CODEX_COOLDOWN_UNTIL = float(data.get("until", 0.0))
    except Exception:
        pass


def set_codex_cooldown(seconds: int = 3600) -> None:
    global CODEX_COOLDOWN_UNTIL
    # Only extend the cooldown; never overwrite a user-reset by writing a fresh
    # value when the file was intentionally removed. If a file exists with a
    # later "until", keep it; otherwise write.
    load_codex_cooldown()
    now = time.time()
    if now < CODEX_COOLDOWN_UNTIL:
        return  # already cooling down, leave the existing file untouched
    CODEX_COOLDOWN_UNTIL = now + seconds
    try:
        COOLDOWN_FILE.write_text(json.dumps({"until": CODEX_COOLDOWN_UNTIL, "reason": "usage_limit"}), encoding="utf-8")
    except OSError:
        pass
    print(f"[cursor-provider-proxy] Codex quota exceeded; cooling down for {seconds}s", flush=True)


def load_agy_cooldown() -> None:
    global AGY_COOLDOWN_UNTIL
    try:
        if AGY_COOLDOWN_FILE.exists():
            data = json.loads(AGY_COOLDOWN_FILE.read_text(encoding="utf-8"))
            AGY_COOLDOWN_UNTIL = float(data.get("until", 0.0))
    except Exception:
        pass


def set_agy_cooldown(seconds: int | None = None) -> None:
    global AGY_COOLDOWN_UNTIL
    AGY_COOLDOWN_UNTIL = time.time() + (seconds or AGY_COOLDOWN_SECONDS)
    try:
        AGY_COOLDOWN_FILE.write_text(json.dumps({"until": AGY_COOLDOWN_UNTIL, "reason": "RESOURCE_EXHAUSTED"}), encoding="utf-8")
        print(f"[cursor-provider-proxy] Antigravity quota exhausted; cooling down for {seconds or AGY_COOLDOWN_SECONDS}s", flush=True)
    except OSError:
        pass


def is_agy_cooling_down() -> bool:
    global AGY_COOLDOWN_UNTIL
    load_agy_cooldown()
    return time.time() < AGY_COOLDOWN_UNTIL


def is_codex_cooling_down() -> bool:
    global CODEX_COOLDOWN_UNTIL
    # Always re-read the cooldown file so deleting it (quota reset) is honored
    # immediately by the running process, and expiry doesn't require a restart.
    load_codex_cooldown()
    return time.time() < CODEX_COOLDOWN_UNTIL


LOCAL_FRONTIER_MODELS = [
    "codex/gpt-6-sol",
    "codex/gpt-6-luna",
    "antigravity/claude-opus-4-6",
    "antigravity/claude-sonnet-4-6",
    "antigravity/gemini-3.8-flash-high",
    "codex/gpt-5.6-luna",
]

OPENCODE_FALLBACK_MODELS = [
    "longcat-2.5-preview-free",
    "step-5-preview-free",
    "glm-5.3-flash",
    "mimo-v2.6-flash",
    "deepseek-v4-flash",
]

LOCAL_FALLBACK_MODELS = [
    "codex/gpt-6-sol",
    "antigravity/gemini-3.8-flash-high",
]

FALLBACK_MODELS = (
    OPENCODE_FALLBACK_MODELS + LOCAL_FRONTIER_MODELS
)
RETRY_STATUSES = {402, 407, 429, 500, 502, 503, 504}


def is_frontier_model(model: str) -> bool:
    lowered = model.lower()
    if any(k in lowered for k in ("gpt-6", "gpt-5.6", "opus", "sonnet", "3.1-pro", "fable-5")):
        return True
    if model in LOCAL_FRONTIER_MODELS:
        return True
    return False


def model_chain(model: str) -> list[str]:
    if not model:
        return list(FALLBACK_MODELS)

    # Priority order:
    # 1. Codex CLI (frontier)
    # 2. Antigravity CLI (frontier)
    # 3. OpenCode Luna/paid
    # 4. OpenCode free (last resort)
    
    chain = []
    
    # Step 1: Codex CLI for matching frontier models
    for m in ["codex/gpt-6-sol", "codex/gpt-6-luna", "codex/gpt-5.6-luna"]:
        if model.lower() in m or m.replace("codex/", "") == model.replace("openai/", "").lower():
            if m not in chain:
                chain.append(m)
    
    # Step 2: Antigravity CLI for frontier models
    for m in ["antigravity/claude-opus-4-6", "antigravity/claude-sonnet-4-6", "antigravity/gemini-3.8-flash-high"]:
        if is_frontier_model(m) and m not in chain:
            chain.append(m)
    
    # Step 3: OpenCode Luna/paid models
    if model.startswith("openai/") or model in OPENAI_BARE_ALIASES.values():
        preferred = OPENAI_OPECODE_PREFERRED.get(model) or model
        if preferred not in chain:
            chain.append(preferred)
    
    # Step 4: OpenCode free tier (last resort)
    for m in OPENCODE_FALLBACK_MODELS:
        if m not in chain:
            chain.append(m)
    
    # Ensure original model is included if not already
    if model not in chain:
        chain.append(model)
    
    return chain


def local_route(model: str) -> tuple[str, str] | None:
    if model in LOCAL_CLI:
        return LOCAL_CLI[model]
    if model.startswith("antigravity/"):
        inner = model.split("/", 1)[1]
        if "opus" in inner:
            return "agy", "claude-opus-4-6-thinking"
        if "sonnet" in inner:
            return "agy", "claude-sonnet-4-6"
        if "gpt-oss" in inner or "120b" in inner:
            return "agy", "gpt-oss-120b-medium"
        return "agy", "gemini-3.8-flash-high"
    if model.startswith("gemini-") or model.startswith("google/gemini-"):
        return "agy", "gemini-3.8-flash-high"
    if model.startswith("codex/"):
        inner = model.split("/", 1)[1]
        if inner.startswith("openai/"):
            inner = inner[len("openai/"):]
        return "codex", inner
    return None


def normalize(model: str) -> tuple[str, str]:
    lowered = model.strip()
    if local_route(lowered):
        return "local", lowered
    for prefix, provider in (
        ("opencode/", "opencode"),
        ("oc/", "opencode"),
        ("opencode-go/", "opencode"),
    ):
        if lowered.startswith(prefix):
            return provider, lowered[len(prefix):]
    # OpenAI model IDs are routed OpenCode-first, with local Codex fallback.
    if lowered.startswith("openai/"):
        inner = lowered[len("openai/"):]
        bare = OPENAI_BARE_ALIASES.get(inner, inner)
        return "opencode", bare
    if lowered in OPENAI_BARE_ALIASES:
        return "opencode", OPENAI_BARE_ALIASES[lowered]
    return "opencode", lowered


def target_path(provider: str, model: str, incoming: str) -> str:
    if provider != "opencode":
        return incoming
    if model in RESPONSES_MODELS:
        return "/responses"
    if model in MESSAGES_MODELS:
        return "/messages"
    if model in CHAT_MODELS:
        return "/chat/completions"
    return incoming


def prompt_from_payload(payload: dict) -> str:
    parts: list[str] = []
    instructions = payload.get("instructions")
    if isinstance(instructions, str) and instructions.strip():
        parts.append(f"system:\n{instructions.strip()}")
    elif isinstance(instructions, list):
        inst_text = text_of(instructions).strip()
        if inst_text:
            parts.append(f"system:\n{inst_text}")

    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user")
        text = text_of(msg.get("content")).strip()
        if role == "tool":
            parts.append(f"Tool result:\n{text}")
        elif text:
            parts.append(f"{role}:\n{text}")

    inp = payload.get("input")
    if isinstance(inp, str) and inp.strip():
        parts.append(f"user:\n{inp.strip()}")
    elif isinstance(inp, list):
        for item in inp:
            if isinstance(item, str) and item.strip():
                parts.append(f"user:\n{item.strip()}")
            elif isinstance(item, dict):
                role = str(item.get("role") or "user")
                item_type = item.get("type")
                if item_type == "function_call":
                    name = item.get("name")
                    args = item.get("arguments")
                    parts.append(f"assistant call {name}:\n{args}")
                elif item_type == "function_call_output":
                    parts.append(f"Tool result:\n{text_of(item.get('output'))}")
                else:
                    text = text_of(item.get("content")).strip()
                    if text:
                        parts.append(f"{role}:\n{text}")

    prompt_field = payload.get("prompt")
    if isinstance(prompt_field, str) and prompt_field.strip():
        parts.append(prompt_field.strip())

    return "\n\n".join(parts).strip() or "Continue."


MAX_CODEX_CHARS = 512_000
MAX_AGY_CHARS = 512_000


def trim_for_codex(text: str, max_chars: int = MAX_CODEX_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    head_len = 200_000
    tail_len = max_chars - head_len - 500
    cut = len(text) - head_len - tail_len
    marker = f"\n\n[... Truncated {cut} characters of middle context to stay within Codex 1MB input limit ...]\n\n"
    return text[:head_len] + marker + text[-tail_len:]


def trim_for_agy(text: str, max_chars: int = MAX_AGY_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    head_len = 300_000
    tail_len = max_chars - head_len - 500
    cut = len(text) - head_len - tail_len
    marker = f"\n\n[... Truncated {cut} characters of middle context to stay within Antigravity input limit ...]\n\n"
    return text[:head_len] + marker + text[-tail_len:]


def run_local_cli(model: str, prompt: str) -> str:
    route = local_route(model)
    if route is None:
        raise RuntimeError(f"No local CLI route for {model}")
    kind, cli_model = route
    # Prompts go through stdin to avoid Windows 32,767 char limit.
    if kind == "agy":
        trimmed = trim_for_agy(prompt)
        command = [
            AGY_BIN,
            "--dangerously-skip-permissions",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--model", cli_model,
        ]
        input_data = json.dumps({"event": "user", "message": {"content": trimmed}}) + "\n"
        timeout = 600
        run_cwd = LOCAL_CWD
    else:
        trimmed = trim_for_codex(prompt)
        command = [
            CODEX_BIN,
            "exec",
            "--json",
            "--ephemeral",
            "--skip-git-repo-check",
            "--color", "never",
            "--ignore-user-config",
            "--dangerously-bypass-approvals-and-sandbox",
            "-m", cli_model,
        ]
        input_data = trimmed
        timeout = 1800
        run_cwd = LOCAL_CWD

    completed = subprocess.run(
        command,
        cwd=run_cwd,
        input=input_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=NO_WINDOW,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(detail[-2000:] or f"{kind} exited {completed.returncode}")
    raw = completed.stdout.strip()
    if kind == "agy":
        texts = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            event = parsed.get("event")
            if event == "step_update":
                delta = (parsed.get("step_update") or {}).get("text_delta")
                if delta:
                    texts.append(delta)
            elif event == "result":
                res = parsed.get("result") or {}
                if res.get("response"):
                    return res["response"]
                if res.get("error"):
                    err_msg = res["error"]
                    if "RESOURCE_EXHAUSTED" in str(err_msg) or "quota" in str(err_msg).lower():
                        set_agy_cooldown()
                    raise RuntimeError(f"Antigravity error: {err_msg}")
        return "".join(texts) if texts else (raw or "Antigravity returned an empty response.")
    texts: list[str] = []
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") in {"agent_message", "message"} and isinstance(item.get("text"), str):
                texts.append(item["text"])
    return "\n".join(texts) if texts else (raw or "Codex returned an empty response.")


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in (None, "text", "input_text", "output_text"):
                parts.append(str(part.get("text") or ""))
        return "".join(parts)
    if content is None:
        return ""
    return str(content)


def short_id(raw, fallback: str = "tool") -> str:
    value = str(raw or fallback)
    if len(value) <= 64:
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]
    return value[:39] + "_" + digest


def append_blocks(messages: list, role: str, blocks: list) -> None:
    if not blocks:
        return
    if messages and messages[-1]["role"] == role and isinstance(messages[-1].get("content"), list):
        messages[-1]["content"].extend(blocks)
        return
    messages.append({"role": role, "content": blocks})


def parse_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}
    return parsed if isinstance(parsed, dict) else {"_value": parsed}


def openai_chat_to_anthropic(payload: dict) -> dict:
    system: list[str] = []
    messages: list[dict] = []
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "system":
            text = text_of(msg.get("content")).strip()
            if text:
                system.append(text)
            continue
        if role == "tool":
            append_blocks(messages, "user", [{
                "type": "tool_result",
                "tool_use_id": short_id(msg.get("tool_call_id"), "tool"),
                "content": text_of(msg.get("content")),
            }])
            continue
        if role == "assistant":
            blocks = []
            text = text_of(msg.get("content")).strip()
            if text:
                blocks.append({"type": "text", "text": text})
            for call in msg.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                blocks.append({
                    "type": "tool_use",
                    "id": short_id(call.get("id"), f"tool_{len(blocks)}"),
                    "name": str(function.get("name") or "tool"),
                    "input": parse_arguments(function.get("arguments")),
                })
            append_blocks(messages, "assistant", blocks)
            continue
        if role == "user":
            text = text_of(msg.get("content"))
            if text:
                append_blocks(messages, "user", [{"type": "text", "text": text}])
    if messages and messages[0]["role"] != "user":
        messages.insert(0, {"role": "user", "content": [{"type": "text", "text": "Continue."}]})
    body = {
        "model": payload.get("model"),
        "max_tokens": int(payload.get("max_tokens") or payload.get("max_completion_tokens") or 16384),
        "messages": messages or [{"role": "user", "content": [{"type": "text", "text": "Continue."}]}],
        "stream": bool(payload.get("stream")),
    }
    if system:
        body["system"] = "\n\n".join(system)
    tools = []
    for tool in payload.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function") if tool.get("type") == "function" else tool
        if not isinstance(function, dict) or not function.get("name"):
            continue
        tools.append({
            "name": function["name"],
            "description": function.get("description") or "",
            "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
        })
    if tools:
        body["tools"] = tools
    return body


def openai_chat_to_responses(payload: dict) -> dict:
    instructions: list[str] = []
    items: list[dict] = []
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "system":
            text = text_of(msg.get("content")).strip()
            if text:
                instructions.append(text)
            continue
        if role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": short_id(msg.get("tool_call_id"), "tool"),
                "output": text_of(msg.get("content")),
            })
            continue
        if role == "assistant":
            text = text_of(msg.get("content")).strip()
            if text:
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
            for call in msg.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                items.append({
                    "type": "function_call",
                    "call_id": short_id(call.get("id"), "tool"),
                    "name": str(function.get("name") or "tool"),
                    "arguments": function.get("arguments") if isinstance(function.get("arguments"), str) else json.dumps(function.get("arguments") or {}),
                })
            continue
        if role == "user":
            text = text_of(msg.get("content"))
            if text:
                items.append({"role": "user", "content": [{"type": "input_text", "text": text}]})
    tools = []
    for tool in payload.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function") or {}
        if function.get("name"):
            tools.append({
                "type": "function",
                "name": function["name"],
                "description": function.get("description") or "",
                "parameters": function.get("parameters") or {"type": "object", "properties": {}},
            })
    body = {
        "model": payload.get("model"),
        "input": items or "Continue.",
        "stream": bool(payload.get("stream")),
    }
    if instructions:
        body["instructions"] = "\n\n".join(instructions)
    if tools:
        body["tools"] = tools
    return body


def iter_sse(response):
    buffer = b""
    event_name = "message"
    data_lines: list[str] = []
    while True:
        chunk = read_chunk(response)
        if not chunk:
            break
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if line.startswith(b"event:"):
                event_name = line[6:].decode("utf-8", "replace").strip()
            elif line.startswith(b"data:"):
                data_lines.append(line[5:].decode("utf-8", "replace").strip())
            elif line == b"" and data_lines:
                yield event_name, "\n".join(data_lines)
                event_name = "message"
                data_lines = []
    if data_lines:
        yield event_name, "\n".join(data_lines)


def read_chunk(response, size: int = 4096) -> bytes:
    """Read whatever is available now.

    HTTPResponse.read(n) blocks until n bytes arrive or EOF, which stalls
    short streaming replies. read1() returns as soon as any data is ready.
    """
    reader = getattr(response, "read1", None)
    if callable(reader):
        return reader(size)
    return response.read(size)


def debug(message: str) -> None:
    if not os.environ.get("PROXY_DEBUG"):
        return
    try:
        with open(Path(__file__).with_name("debug.log"), "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except OSError:
        pass


def shorten_ids_inplace(payload: dict) -> None:
    for idx, msg in enumerate(payload.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        if "tool_call_id" in msg:
            val = str(msg.get("tool_call_id") or "").strip()
            msg["tool_call_id"] = short_id(val, f"tool_{idx}")
        for cidx, call in enumerate(msg.get("tool_calls") or []):
            if isinstance(call, dict):
                val = str(call.get("id") or "").strip()
                call["id"] = short_id(val, f"call_{idx}_{cidx}")
    items = payload.get("input")
    if isinstance(items, list):
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            if "call_id" in item:
                val = str(item.get("call_id") or "").strip()
                item["call_id"] = short_id(val, f"call_{idx}")
            if "id" in item and isinstance(item.get("id"), str):
                val = str(item.get("id") or "").strip()
                if not val or val.startswith(("fc_", "call_", "fco_")):
                    item["id"] = short_id(val, f"item_{idx}")


def finish_reason_from_anthropic(reason: str | None) -> str:
    return {
        "end_turn": "stop",
        "max_tokens": "length",
        "tool_use": "tool_calls",
        "stop_sequence": "stop",
    }.get(reason or "", "stop")


def error_text(payload: bytes) -> str:
    text = payload.decode("utf-8", "replace").strip()
    data = ""
    for line in text.splitlines():
        if line.startswith("data:"):
            data = line[5:].strip()
    candidate = data or text
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError:
        return text[:500] or "upstream request failed"
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])
    if isinstance(obj, dict) and obj.get("message"):
        return str(obj["message"])
    return text[:500] or "upstream request failed"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _authorized(self) -> bool:
        expected = client_key_hash()
        token = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not expected or not token:
            return False
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, expected)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in {"/health", "/health/liveliness"}:
            self._send(200, b'{"status":"ok","providers":["opencode","codex","antigravity"]}', "application/json")
            return
        if not self._authorized():
            self._send(401, b'{"error":"unauthorized"}', "application/json")
            return
        if path == "/v1/models":
            self._send(200, json.dumps(self._models()).encode("utf-8"), "application/json")
            return
        self._proxy(b"")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length)
        if not self._authorized():
            self._send(401, b'{"error":"unauthorized"}', "application/json")
            return
        self._proxy(body)

    def _models(self) -> dict:
        data = []
        seen = set()
        for provider, base, key in (
            ("opencode", OPENCODE_BASE, self.headers.get("Authorization", "")),
        ):
            try:
                request = Request(
                    base + "/models",
                    headers={"Authorization": key, "Accept": "application/json", "User-Agent": USER_AGENT},
                )
                with urlopen(request, timeout=20) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                for item in payload.get("data", []):
                    model = item.get("id")
                    if isinstance(model, str) and model not in seen:
                        seen.add(model)
                        data.append({"id": model, "object": "model", "owned_by": provider})
            except (OSError, HTTPError, URLError, json.JSONDecodeError, KeyError):
                continue
        for model in sorted(OPENCODE_MODELS):
            if model not in seen:
                data.append({"id": model, "object": "model", "owned_by": "opencode"})
        for model, (kind, _) in LOCAL_CLI.items():
            data.append({"id": model, "object": "model", "owned_by": "antigravity" if kind == "agy" else "codex"})
        return {"object": "list", "data": data}

    def _proxy(self, body: bytes) -> None:
        incoming = self.path.split("?", 1)[0]
        if incoming.startswith("/v1/"):
            incoming = incoming[3:]
        requested = model_id(body)
        if requested.startswith(DISABLED_PREFIXES):
            self._send(400, b'{"error":{"message":"OpenLimits is disabled; select an OpenCode or local model.","type":"invalid_request_error"}}', "application/json")
            return
        _, model = normalize(requested)
        try:
            original = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            original = {}
        if not isinstance(original, dict) or not model:
            self._send(400, b'{"error":{"message":"Request has no model.","type":"invalid_request_error"}}', "application/json")
            return
        include_usage = bool((original.get("stream_options") or {}).get("include_usage"))
        last_status = 502
        chain = model_chain(model)
        for index, candidate in enumerate(chain):
            candidate_provider, _ = normalize(candidate)
            attempts = 1
            for attempt in range(attempts):
                if attempt:
                    time.sleep(0.3)
                completion_id = "chatcmpl-" + uuid.uuid4().hex
                ok, status, message = self._try_model(original, candidate, incoming, include_usage, echo_model=requested or model, completion_id=completion_id)
                if ok:
                    if candidate != model:
                        print(f"[cursor-provider-proxy] fallback {model} -> {candidate}", flush=True)
                    return
                last_status, last_message = status, message
                print(f"[cursor-provider-proxy] fail {candidate} attempt={attempt + 1} status={status} {message[:180]}", flush=True)
                if status not in RETRY_STATUSES or status == 504:
                    break
        # If the last error was a 429 (quota limit), keep it as 429 so the
        # client sees a real rate-limit error instead of a silent 502.
        final_status = last_status if last_status in (400, 401, 402, 403, 404, 409, 410, 413, 418, 422, 429, 500, 501, 502, 503, 504, 505, 507, 509, 510, 511) else 502
        err_type = "rate_limit_exceeded" if final_status == 429 else "invalid_request_error"
        self._send(
            final_status,
            json.dumps({"error": {"message": last_message, "type": err_type}}).encode("utf-8"),
            "application/json",
        )

    def _try_model(self, original: dict, model: str, incoming: str, include_usage: bool, echo_model: str = "", completion_id: str = "") -> tuple[bool, int, str]:
        provider, model = normalize(model)
        payload = json.loads(json.dumps(original))
        payload["model"] = model
        if provider == "local":
            route = local_route(model)
            if route and route[0] == "codex" and is_codex_cooling_down():
                remaining = int(max(0, CODEX_COOLDOWN_UNTIL - time.time()))
                print(f"[cursor-provider-proxy] codex on quota cooldown ({remaining}s remaining), skipping {model}", flush=True)
                return False, 429, f"Codex quota exceeded (cooldown {remaining}s remaining)"
            if route and route[0] == "agy" and is_agy_cooling_down():
                remaining = int(max(0, AGY_COOLDOWN_UNTIL - time.time()))
                print(f"[cursor-provider-proxy] agy on quota cooldown ({remaining}s remaining), skipping {model}", flush=True)
                return False, 429, f"Antigravity quota exceeded (cooldown {remaining}s remaining)"
            if not completion_id:
                completion_id = "chatcmpl-" + uuid.uuid4().hex
            return self._serve_local(payload, model, include_usage, echo_model, completion_id)
        shorten_ids_inplace(payload)
        translate = ""
        path = target_path(provider, model, incoming or "/chat/completions")
        if provider == "opencode" and incoming in {"/chat/completions", "/messages", "/responses", ""} and "messages" in payload:
            if model in MESSAGES_MODELS:
                payload = openai_chat_to_anthropic(payload)
                translate = "anthropic"
                path = "/messages"
            elif model in RESPONSES_MODELS:
                payload = openai_chat_to_responses(payload)
                translate = "responses"
                path = "/responses"
        encoded = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if translate and payload.get("stream") else "application/json",
            "User-Agent": USER_AGENT,
        }
        if provider == "opencode":
            headers["Authorization"] = self.headers.get("Authorization", "")
            headers["x-opencode-session"] = self.headers.get("x-opencode-session") or session_id(encoded)
            if model in MESSAGES_MODELS:
                token = headers["Authorization"].removeprefix("Bearer ").strip()
                headers["x-api-key"] = token
                headers["anthropic-version"] = "2023-06-01"
        else:
            return False, 400, f"Provider {provider} is disabled"
        print(f"[cursor-provider-proxy] {provider} {model} {path} translate={translate or '-'}", flush=True)
        request = Request(
            OPENCODE_BASE + path,
            data=encoded,
            headers=headers,
            method="POST",
        )
        if provider == "opencode" and is_opencode_usage_limited():
            remaining = int(max(0, OPENCODE_USAGE_LIMIT_UNTIL - time.time()))
            print(f"[cursor-provider-proxy] opencode skip {model} (quota limit {remaining}s remaining)", flush=True)
            return False, 429, f"OpenCode Go usage limit exceeded (cooldown {remaining}s remaining)"
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as exc:
            raw = exc.read()
            if exc.code == 429 and b"GoUsageLimitError" in raw:
                set_opencode_usage_limit()
            message = error_text(raw)
            return False, exc.code, message
        except (URLError, TimeoutError, OSError) as exc:
            return False, 504, f"Upstream connection timeout or error: {exc}"
        content_type = response.headers.get("Content-Type", "application/json")
        if translate and payload.get("stream"):
            if not completion_id:
                completion_id = "chatcmpl-" + uuid.uuid4().hex
            self._translate_stream(response, translate, model, include_usage, completion_id)
            response.close()
            return True, 200, ""
        if translate:
            try:
                raw = response.read()
            except (OSError, TimeoutError) as exc:
                response.close()
                return False, 504, f"Upstream read error: {exc}"
            response.close()
            if not completion_id:
                completion_id = "chatcmpl-" + uuid.uuid4().hex
            translated = self._translate_json(raw, translate, model, completion_id)
            if echo_model:
                try:
                    parsed_json = json.loads(translated.decode("utf-8"))
                    if isinstance(parsed_json, dict) and "model" in parsed_json:
                        parsed_json["model"] = echo_model
                        translated = json.dumps(parsed_json).encode("utf-8")
                except (UnicodeDecodeError, json.JSONDecodeError, KeyError):
                    pass
            self._send(200, translated, "application/json")
            return True, 200, ""
        if "text/event-stream" in content_type:
            try:
                first_chunk = read_chunk(response)
            except (OSError, TimeoutError) as exc:
                response.close()
                return False, 504, f"Upstream read timeout: {exc}"
            if not first_chunk:
                response.close()
                return False, 502, "Upstream returned an empty event stream."

            first_text = first_chunk.decode("utf-8", "replace").strip()
            if "error" in first_text.lower():
                try:
                    for line in first_text.splitlines():
                        line = line.strip()
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if not line or line == "[DONE]":
                            continue
                        parsed = json.loads(line)
                        if isinstance(parsed, dict) and parsed.get("error"):
                            err_obj = parsed["error"]
                            err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                            err_code = (err_obj.get("code") if isinstance(err_obj, dict) else None) or 502
                            response.close()
                            code_int = int(err_code) if isinstance(err_code, int) or (isinstance(err_code, str) and str(err_code).isdigit()) else 502
                            return False, code_int if 400 <= code_int <= 599 else 502, str(err_msg or "Upstream stream error")
                except json.JSONDecodeError:
                    pass
            elif first_text == "data: [DONE]":
                response.close()
                return False, 502, "Upstream returned empty stream without content."

            try:
                self.send_response(response.status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(first_chunk)
                self.wfile.flush()
                while True:
                    chunk = read_chunk(response)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError as exc:
                print(f"[cursor-provider-proxy] client connection closed during streaming: {exc}", flush=True)
            finally:
                response.close()
            return True, 200, ""
        try:
            raw = response.read()
        except (OSError, TimeoutError) as exc:
            response.close()
            return False, 504, f"Upstream read error: {exc}"
        finally:
            response.close()
        try:
            parsed = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(parsed, dict) and parsed.get("error"):
                err_obj = parsed["error"]
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                err_code = (err_obj.get("code") if isinstance(err_obj, dict) else None) or 502
                code_int = int(err_code) if isinstance(err_code, int) or (isinstance(err_code, str) and str(err_code).isdigit()) else 502
                return False, code_int if 400 <= code_int <= 599 else 502, str(err_msg or "Upstream error")
        except json.JSONDecodeError:
            pass
        if echo_model:
            try:
                parsed_json = json.loads(raw.decode("utf-8"))
                if isinstance(parsed_json, dict) and "model" in parsed_json:
                    parsed_json["model"] = echo_model
                    raw = json.dumps(parsed_json).encode("utf-8")
            except (UnicodeDecodeError, json.JSONDecodeError, KeyError):
                pass
        self._send(200, raw, content_type)
        return True, 200, ""

    def _comment(self, text: str = "keep-alive") -> None:
        try:
            self.wfile.write(f": {text}\n\n".encode("utf-8"))
            self.wfile.flush()
        except OSError:
            pass

    def _serve_local(self, payload: dict, model: str, include_usage: bool, echo_model: str = "", completion_id: str = "") -> tuple[bool, int, str]:
        route = local_route(model)
        if route is None:
            return False, 400, f"No local CLI route for {model}"
        kind, cli_model = route
        prompt = prompt_from_payload(payload)
        # Echo the client's requested model id so Agnes keys the response to the
        # prompt that asked for it (prevents out-of-order / piled-up replies).
        response_model = echo_model or model
        print(f"[cursor-provider-proxy] local {model} ({kind}:{cli_model}, prompt_len={len(prompt)}, response_model={response_model})", flush=True)

        if not payload.get("stream"):
            try:
                text = run_local_cli(model, prompt)
            except Exception as exc:
                return False, 502, str(exc)
            body = {
                "id": completion_id or "chatcmpl-local",
                "object": "chat.completion",
                "model": response_model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            }
            self._send(200, json.dumps(body).encode("utf-8"), "application/json")
            return True, 200, ""

        if kind == "agy":
            trimmed = trim_for_agy(prompt)
            if len(trimmed) != len(prompt):
                print(f"[cursor-provider-proxy] trimmed prompt for agy from {len(prompt)} to {len(trimmed)} chars", flush=True)
            command = [
                AGY_BIN,
                "--dangerously-skip-permissions",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--model", cli_model,
            ]
            run_cwd = LOCAL_CWD
            input_data = json.dumps({"event": "user", "message": {"content": trimmed}}) + "\n"
        else:
            trimmed = trim_for_codex(prompt)
            if len(trimmed) != len(prompt):
                print(f"[cursor-provider-proxy] trimmed prompt for codex from {len(prompt)} to {len(trimmed)} chars", flush=True)
            command = [
                CODEX_BIN,
                "exec",
                "--json",
                "--ephemeral",
                "--skip-git-repo-check",
                "--color", "never",
                "--ignore-user-config",
                "--dangerously-bypass-approvals-and-sandbox",
                "-m", cli_model,
            ]
            run_cwd = LOCAL_CWD
            input_data = trimmed

        try:
            proc = subprocess.Popen(
                command,
                cwd=run_cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=NO_WINDOW,
            )
        except Exception as exc:
            return False, 502, f"Failed to start {kind}: {exc}"

        try:
            proc.stdin.write(input_data)
            proc.stdin.flush()
            proc.stdin.close()
        except Exception as exc:
            print(f"[cursor-provider-proxy] error feeding stdin to {kind}: {exc}", flush=True)

        wfile_lock = threading.Lock()
        stream_started = False
        has_sent_content = False
        last_usage = None

        def ensure_stream() -> None:
            nonlocal stream_started
            with wfile_lock:
                if stream_started:
                    return
                stream_started = True
                self._begin_openai_stream()
                self._chunk(completion_id or "chatcmpl-local", response_model, {"role": "assistant"})

        def safe_chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> None:
            with wfile_lock:
                self._chunk(completion_id or "chatcmpl-local", response_model, delta, finish, usage)

        def safe_write_comment(text: str = "keep-alive") -> None:
            with wfile_lock:
                self._comment(text)

        stop_keepalive = threading.Event()

        def keepalive_worker():
            while not stop_keepalive.wait(2.5):
                if stream_started:
                    safe_write_comment("keep-alive")

        t = threading.Thread(target=keepalive_worker, daemon=True)
        t.start()

        codex_error_msg = ""

        try:
            if kind == "agy":
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    event = data.get("event")
                    if event == "step_update":
                        su = data.get("step_update") or {}
                        delta = su.get("text_delta")
                        if delta:
                            ensure_stream()
                            safe_chunk({"content": delta})
                            has_sent_content = True
                        if su.get("usage"):
                            last_usage = su["usage"]
                    elif event == "result":
                        res = data.get("result") or {}
                        if res.get("usage"):
                            last_usage = res["usage"]
                        if res.get("response") and not has_sent_content:
                            ensure_stream()
                            safe_chunk({"content": res["response"]})
                            has_sent_content = True
                        if res.get("error"):
                            err_msg = res["error"]
                            if stream_started:
                                safe_chunk({"content": f"\n\n[Antigravity error: {err_msg}]"})
                                has_sent_content = True
            else:
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") in {"error", "turn.failed"}:
                        err_obj = data.get("error") if isinstance(data.get("error"), dict) else {}
                        err_text = str(data.get("message") or err_obj.get("message") or "")
                        if "usage limit" in err_text.lower() or "credits" in err_text.lower():
                            set_codex_cooldown()
                        codex_error_msg = err_text
                    elif data.get("type") == "item.completed":
                        item = data.get("item") or {}
                        if item.get("type") in {"agent_message", "message"} and isinstance(item.get("text"), str):
                            ensure_stream()
                            safe_chunk({"content": item["text"]})
                            has_sent_content = True
        except Exception as exc:
            print(f"[cursor-provider-proxy] streaming loop exception: {exc}", flush=True)
        finally:
            stop_keepalive.set()
            t.join(timeout=1.0)

        err = ""
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        if proc.stderr:
            try:
                err = proc.stderr.read().strip()
            except Exception:
                pass

        if proc.returncode != 0 and not has_sent_content:
            if "usage limit" in err.lower() or "credits" in err.lower():
                set_codex_cooldown()
            msg = codex_error_msg or err[-300:] or 'process error'
            if not stream_started:
                status = 429 if "usage limit" in msg.lower() or "credits" in msg.lower() else 502
                return False, status, f"{kind} exited {proc.returncode}: {msg}"
            safe_chunk({"content": f"[{kind} error: {msg}]"})

        if not stream_started:
            return False, 502, f"{kind} produced no output"

        safe_chunk({}, finish="stop")
        if include_usage:
            u = {
                "prompt_tokens": last_usage.get("input_tokens", 0),
                "completion_tokens": last_usage.get("output_tokens", 0),
                "total_tokens": last_usage.get("total_tokens", 0),
            } if last_usage else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            safe_chunk({}, usage=u)
        with wfile_lock:
            self._sse(None)
        return True, 200, ""

    def _sse(self, obj) -> None:
        try:
            if obj is None:
                self.wfile.write(b"data: [DONE]\n\n")
            else:
                self.wfile.write(b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n")
            self.wfile.flush()
        except OSError:
            pass

    def _begin_openai_stream(self) -> None:
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
        except OSError:
            pass

    def _chunk(self, completion_id: str, model: str, delta: dict, finish: str | None = None, usage: dict | None = None) -> None:
        self._sse({
            "id": completion_id,
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [] if usage and not delta and finish is None else [{
                "index": 0,
                "delta": delta,
                "finish_reason": finish,
            }],
            **({"usage": usage} if usage else {}),
        })

    def _translate_stream(self, response, kind: str, model: str, include_usage: bool, completion_id: str = "") -> None:
        started = False
        completion_id = completion_id or "chatcmpl-proxy"
        tool_indexes: dict[int, int] = {}
        next_tool = 0
        finish = "stop"
        usage = None

        def ensure() -> None:
            nonlocal started
            if started:
                return
            started = True
            self._begin_openai_stream()
            self._chunk(completion_id, model, {"role": "assistant"})

        for event_name, data in iter_sse(response):
            if os.environ.get("PROXY_DEBUG"):
                debug(f"UPSTREAM_EVENT kind={kind} name={event_name} data={data[:1000]}")
            if data == "[DONE]":
                continue
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            event_type = str(obj.get("type") or event_name)
            if event_type == "error" or event_name == "error" or obj.get("error"):
                message = error_text(data.encode("utf-8"))
                if not started:
                    self._send(400, json.dumps({"error": {"message": message, "type": "invalid_request_error"}}).encode("utf-8"), "application/json")
                    return
                ensure()
                self._chunk(completion_id, model, {"content": message}, "stop")
                self._sse(None)
                return
            if kind == "anthropic":
                if event_type == "message_start":
                    message = obj.get("message") or {}
                    completion_id = str(message.get("id") or completion_id)
                    input_tokens = (message.get("usage") or {}).get("input_tokens")
                    if isinstance(input_tokens, int):
                        usage = {"prompt_tokens": input_tokens, "completion_tokens": 0, "total_tokens": input_tokens}
                elif event_type == "content_block_start":
                    block = obj.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        ensure()
                        index = next_tool
                        tool_indexes[int(obj.get("index") or 0)] = index
                        next_tool += 1
                        self._chunk(completion_id, model, {"tool_calls": [{
                            "index": index,
                            "id": block.get("id") or f"tool_{index}",
                            "type": "function",
                            "function": {"name": block.get("name") or "tool", "arguments": ""},
                        }]})
                elif event_type == "content_block_delta":
                    delta = obj.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        ensure()
                        self._chunk(completion_id, model, {"content": delta.get("text")})
                    elif delta.get("type") == "input_json_delta":
                        ensure()
                        index = tool_indexes.get(int(obj.get("index") or 0), 0)
                        self._chunk(completion_id, model, {"tool_calls": [{
                            "index": index,
                            "function": {"arguments": delta.get("partial_json") or ""},
                        }]})
                elif event_type == "message_delta":
                    finish = finish_reason_from_anthropic((obj.get("delta") or {}).get("stop_reason"))
                    output_tokens = (obj.get("usage") or {}).get("output_tokens")
                    if isinstance(output_tokens, int):
                        prompt = (usage or {}).get("prompt_tokens", 0)
                        usage = {"prompt_tokens": prompt, "completion_tokens": output_tokens, "total_tokens": prompt + output_tokens}
            else:
                if event_type == "response.output_text.delta" and obj.get("delta"):
                    ensure()
                    self._chunk(completion_id, model, {"content": obj.get("delta")})
                elif event_type == "response.output_item.added":
                    item = obj.get("item") or {}
                    if item.get("type") == "function_call":
                        ensure()
                        index = next_tool
                        next_tool += 1
                        tool_indexes[index] = index
                        self._chunk(completion_id, model, {"tool_calls": [{
                            "index": index,
                            "id": item.get("call_id") or item.get("id") or f"tool_{index}",
                            "type": "function",
                            "function": {"name": item.get("name") or "tool", "arguments": ""},
                        }]})
                elif event_type == "response.function_call_arguments.delta":
                    ensure()
                    self._chunk(completion_id, model, {"tool_calls": [{
                        "index": max(next_tool - 1, 0),
                        "function": {"arguments": obj.get("delta") or ""},
                    }]})
                elif event_type in {"response.completed", "response.incomplete"}:
                    finish = "tool_calls" if next_tool else "stop"
                    response_usage = ((obj.get("response") or {}).get("usage") or {})
                    if response_usage:
                        prompt = int(response_usage.get("input_tokens") or 0)
                        output = int(response_usage.get("output_tokens") or 0)
                        usage = {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output}
        if not started:
            self._send(502, b'{"error":{"message":"Upstream returned an empty stream.","type":"proxy_error"}}', "application/json")
            return
        self._chunk(completion_id, model, {}, finish)
        if include_usage and usage:
            self._chunk(completion_id, model, {}, None, usage)
        self._sse(None)

    def _translate_json(self, raw: bytes, kind: str, model: str, completion_id: str = "") -> bytes:
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return raw
        content = ""
        tool_calls = []
        finish = "stop"
        usage = None
        completion_id = completion_id or "chatcmpl-proxy"
        if kind == "anthropic":
            completion_id = str(obj.get("id") or completion_id)
            finish = finish_reason_from_anthropic(obj.get("stop_reason"))
            for block in obj.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    content += str(block.get("text") or "")
                elif block.get("type") == "tool_use":
                    tool_calls.append({
                        "id": block.get("id") or f"tool_{len(tool_calls)}",
                        "type": "function",
                        "function": {"name": block.get("name") or "tool", "arguments": json.dumps(block.get("input") or {})},
                    })
            token_usage = obj.get("usage") or {}
            if token_usage:
                prompt = int(token_usage.get("input_tokens") or 0)
                output = int(token_usage.get("output_tokens") or 0)
                usage = {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output}
        if kind == "responses":
            # OpenCode Responses API returns non-OpenAI "output" messages.
            completion_id = str(obj.get("id") or completion_id)
            if isinstance(obj.get("output"), list):
                for item in obj.get("output"):
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "message":
                        for block in item.get("content") or []:
                            if isinstance(block, dict) and block.get("type") == "output_text":
                                content += str(block.get("text") or "")
            elif isinstance(obj.get("output_text"), str):
                content = obj.get("output_text")
            token_usage = obj.get("usage") or {}
            if token_usage:
                prompt = int(token_usage.get("input_tokens") or 0)
                output = int(token_usage.get("output_tokens") or 0)
                usage = {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output}
            status = str(obj.get("status") or "").lower()
            finish = "length" if status == "incomplete" else "stop"
        message = {"role": "assistant", "content": content or None}
        if tool_calls:
            message["tool_calls"] = tool_calls
        result = {
            "id": completion_id,
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        }
        if usage:
            result["usage"] = usage
        return json.dumps(result).encode("utf-8")

    def _send(self, status: int, payload: bytes, content_type: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass

    def log_message(self, fmt: str, *args) -> None:
        print(f"[cursor-provider-proxy] {self.address_string()} {fmt % args}", flush=True)


class DualStackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


if __name__ == "__main__":
    count = refresh_opencode_registry()
    print(f"[cursor-provider-proxy] opencode registry models={count} "
          f"chat={len(CHAT_MODELS)} responses={len(RESPONSES_MODELS)} messages={len(MESSAGES_MODELS)}", flush=True)
    server = DualStackServer((HOST, PORT), Handler)
    print(f"[cursor-provider-proxy] listening on port {PORT} (dual-stack IPv4/IPv6)", flush=True)
    server.serve_forever()


