"""Authoritative executable backend and tool-surface registry."""

AGENT_BACKENDS = ("agent-sdk", "messages-api")
OPEN_MODEL_BACKENDS = ("tinker",)
EXECUTION_BACKENDS = tuple(sorted((*AGENT_BACKENDS, *OPEN_MODEL_BACKENDS)))
TOOL_SURFACES = ("ours", "web")
