"""Known OpenAI-compatible API providers (presets for the Agent settings UI).

Official APIs and mainstream aggregators are listed. Unofficial resale relays
are intentionally not included: resold keys usually violate provider terms and
expose the key to a third party.
"""

PRESETS = [
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow（国内直连）",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen2.5-7B-Instruct"],
        "key_hint": "sk-...",
        "note": "国内直连、人民币充值；需实名认证。提供 OpenAI 兼容接口。",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter（全球模型聚合）",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "google/gemini-2.0-flash-001", "deepseek/deepseek-chat"],
        "key_hint": "sk-or-v1-...",
        "note": "一个 Key 调用多家模型；国内访问可能需要代理（设置 HTTPS_PROXY）。",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "key_hint": "sk-...",
        "note": "官方接口，OpenAI 兼容。",
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼 DashScope（兼容模式）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max"],
        "key_hint": "sk-...",
        "note": "百炼 OpenAI 兼容模式。",
    },
    {
        "id": "ark",
        "name": "火山方舟 Ark",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": [],
        "key_hint": "",
        "note": "模型名称填写方舟推理接入点 ID（ep-...）或该平台支持的模型名。",
    },
    {
        "id": "zhipu",
        "name": "智谱 BigModel",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-flash", "glm-4-plus"],
        "key_hint": "",
        "note": "OpenAI 兼容接口。",
    },
    {
        "id": "moonshot",
        "name": "Moonshot Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k"],
        "key_hint": "sk-...",
        "note": "OpenAI 兼容接口。",
    },
    {
        "id": "ollama",
        "name": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5:7b", "llama3.1:8b"],
        "key_hint": "ollama",
        "note": "本机模型，无需真实 Key（填任意值，如 ollama）；本机或局域网地址（127.0.0.1、192.168.x.x 等）可用 http。",
    },
]
