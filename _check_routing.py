import proxy

MODELS = [
    "deepseek-flash", "glm-5.1", "omen-alpha", "minimax-m2.5", "qwen3.6-plus",
    "qwen3.7-max", "qwen3.8-max", "qwen3.8-flash", "qwen3.7-plus", "grok-4.7",
    "grok-4.6", "gpt-6-luna", "gpt-5.6-luna", "muse-spark-1.3-contributor",
    "muse-spark-1.2-contributor", "claude-haiku-5-5", "minimax-m3", "minimax-m2.7",
    "step-5-preview-free", "longcat-2.5-preview-free", "longcat-2.0", "kimi-k3",
    "kimi-k2.7-code", "kimi-k2.6", "hy3", "hy4-preview", "space-bunny",
    "glm-5.3", "glm-5.3-flash", "glm-5.2", "deepseek-v4-pro", "deepseek-v4-flash",
    "deepseek-v4.1-flash", "deepseek-v4-flash-vision-exp", "mimo-v2.5",
    "mimo-v2.5-pro", "mimo-v2.6-flash", "mimo-v2.6-pro",
    "openai/gpt-6.1-sol", "openai/gpt-6-sol", "openai/gpt-6-astra", "openai/gpt-6-luna",
    "anthropic/claude-opus-5.5", "anthropic/claude-opus-5", "anthropic/claude-sonnet-5",
    "anthropic/claude-haiku-4.5", "anthropic/fable-5", "z-ai/glm-5.3",
    "z-ai/glm-5.3-flash", "z-ai/glm-5.2", "z-ai/glm-5-turbo", "minimax/minimax-m3",
    "deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-flash",
]

print("REGISTRY_REFRESH", proxy.refresh_opencode_registry())
print("chat", len(proxy.CHAT_MODELS), "responses", len(proxy.RESPONSES_MODELS), "messages", len(proxy.MESSAGES_MODELS))
counts = {"opencode": 0, "openlimits": 0}
for model in MODELS:
    provider, normalized = proxy.normalize(model)
    counts[provider] += 1
    print(f"{model:38} {provider:11} {proxy.target_path(provider, normalized, '/chat/completions')}")
print("TOTALS", counts)
