"""Authoritative executable backend and tool-surface registry."""

AGENT_BACKENDS = ("agent-sdk", "messages-api")
OPEN_MODEL_BACKENDS = ("tinker",)
DETERMINISTIC_BACKEND = "deterministic-local"
DETERMINISTIC_MODELS = ("oracle", "over-refuse", "wrong-baseline")
DETERMINISTIC_TOOL_SURFACE = "none"
AGENT_TOOL_SURFACES = ("ours", "web")
EXECUTION_BACKENDS = tuple(
    sorted((*AGENT_BACKENDS, *OPEN_MODEL_BACKENDS, DETERMINISTIC_BACKEND))
)
TOOL_SURFACES = (DETERMINISTIC_TOOL_SURFACE, *AGENT_TOOL_SURFACES)
MODEL_IDENTITIES = (
    *DETERMINISTIC_MODELS,
    "Qwen/Qwen3-8B",
    "Qwen/Qwen3.5-4B",
    "claude-haiku-4-5",
    "claude-opus-4-8",
    "claude-sonnet-4-6",
)
