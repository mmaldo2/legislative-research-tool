"""Framework-neutral contracts for serving and evaluating research-agent runs."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RuntimeArm(StrEnum):
    """The three preregistered successor-spike runtime configurations."""

    BARE = "bare"
    DEEP_DEFAULT = "deep_default"
    DEEP_LEGISLATIVE = "deep_legislative"


class RunStatus(StrEnum):
    COMPLETED = "completed"
    REFUSED = "refused"
    APPARATUS_FAILURE = "apparatus_failure"


class FailureKind(StrEnum):
    PROVIDER = "provider"
    TOOL = "tool"
    RUNTIME = "runtime"
    CONTRACT = "contract"


class RefusalEvidencePolicy(StrEnum):
    """Serving-time evidence requirements for structured refusal outcomes."""

    NONE = "none"
    AUTHORITATIVE_PERSON_ID = "authoritative_person_id"


class TraceEventType(StrEnum):
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    FINAL_RESPONSE = "final_response"


class TerminalPhase(StrEnum):
    """Framework-neutral point at which a research invocation terminated."""

    NOT_STARTED = "not_started"
    GRAPH_EXCEPTION = "graph_exception"
    CONTRACT_REJECTED = "contract_rejected"
    COMPLETED = "completed"


class CompletionProvenance(StrEnum):
    """Where recoverable assistant completion content was observed."""

    NONE = "none"
    ASSISTANT_MESSAGE = "assistant_message"
    CALLBACK_GENERATION = "callback_generation"
    PROVIDER_STRUCTURED_RESPONSE = "provider_structured_response"


class ContentFingerprint(BaseModel):
    """Safe evidence that content existed without copying untrusted text into summaries."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    present: bool
    byte_count: int = Field(ge=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest_matches_presence(self) -> ContentFingerprint:
        if self.present != (self.sha256 is not None):
            raise ValueError("present content requires sha256 and absent content forbids it")
        if not self.present and self.byte_count:
            raise ValueError("absent content must have zero bytes")
        return self

    @classmethod
    def from_bytes(cls, content: bytes | None) -> ContentFingerprint:
        if content is None:
            return cls(present=False, byte_count=0, sha256=None)
        return cls(
            present=True,
            byte_count=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
        )

    @classmethod
    def from_text(cls, content: str | None) -> ContentFingerprint:
        return cls.from_bytes(content.encode("utf-8") if content is not None else None)


class RequestMessageShape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: str = Field(min_length=1)
    content_bytes: int = Field(ge=0)
    tool_call_count: int = Field(ge=0)
    tool_call_id_present: bool


class ModelCallTrace(BaseModel):
    """What LangChain exposed for one model call after adapter extraction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    request_message_shapes: tuple[RequestMessageShape, ...]
    parsed_content: ContentFingerprint
    parsed_reasoning: ContentFingerprint
    tool_call_count: int = Field(ge=0)
    finish_reason: str | None = None
    provider_model: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    latency_ms: float = Field(ge=0)
    overlapped_call: bool = False
    error_type: str | None = None
    error_message: str | None = None


class ProviderCallTrace(BaseModel):
    """Safe metadata observed at the raw OpenAI-compatible HTTP boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    method: str = Field(min_length=1)
    url_path: str = Field(min_length=1)
    request_body: ContentFingerprint
    request_message_shapes: tuple[RequestMessageShape, ...]
    request_model: str | None = None
    response_received: bool
    status_code: int | None = Field(default=None, ge=100, le=599)
    response_body: ContentFingerprint
    response_json_valid: bool | None = None
    provider_content: ContentFingerprint
    provider_reasoning: ContentFingerprint
    tool_call_count: int = Field(ge=0)
    finish_reason: str | None = None
    response_model: str | None = None
    system_fingerprint: str | None = None
    request_id: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    prompt_eval_duration_ns: int | None = Field(default=None, ge=0)
    eval_duration_ns: int | None = Field(default=None, ge=0)
    latency_ms: float = Field(ge=0)


class DecodingConfig(BaseModel):
    """Serializable request-time decoding identity.

    ``top_k=None`` is an explicit policy value for providers whose request API does not
    expose top-k sampling. It is distinct from an absent decoding contract.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    temperature: float = Field(ge=0, le=2, strict=True, allow_inf_nan=False)
    top_p: float = Field(gt=0, le=1, strict=True, allow_inf_nan=False)
    top_k: int | None = Field(ge=1, strict=True)
    seed: int = Field(ge=0, strict=True)


class RuntimeConfig(BaseModel):
    """Serializable runtime identity; no framework-specific objects may enter this model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    arm: RuntimeArm
    model: str = Field(min_length=1)
    provider: str = Field(default="auto", min_length=1)
    provider_implementation: str | None = Field(
        default=None,
        min_length=1,
        exclude_if=lambda value: value is None,
    )
    endpoint: str | None = None
    model_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    tool_names: tuple[str, ...]
    system_prompt: str
    decoding: DecodingConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    refusal_evidence_policy: RefusalEvidencePolicy = Field(
        default=RefusalEvidencePolicy.NONE,
        exclude_if=lambda value: value is RefusalEvidencePolicy.NONE,
    )
    max_model_calls: int = Field(default=6, ge=1, le=50)
    max_total_tokens: int | None = Field(
        default=None,
        ge=1,
        exclude_if=lambda value: value is None,
    )
    context_window_tokens: int | None = Field(
        default=None,
        ge=1,
        exclude_if=lambda value: value is None,
    )
    timeout_seconds: float = Field(default=600.0, gt=0)

    @model_validator(mode="after")
    def _unique_tools(self) -> RuntimeConfig:
        if len(set(self.tool_names)) != len(self.tool_names):
            raise ValueError("tool_names must be unique")
        if self.provider == "local_openai_compatible" and not self.endpoint:
            raise ValueError("local_openai_compatible requires an endpoint")
        return self

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


class ResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TraceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=0)
    type: TraceEventType
    call_id: str | None = None
    name: str | None = None
    arguments: dict[str, Any] | None = None
    content: Any = None
    error: str | None = None


class RunMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    latency_ms: float = Field(default=0.0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)


class ApparatusFailure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: FailureKind
    message: str
    exception_type: str | None = None


class ResearchRunResult(BaseModel):
    """A total outcome: model results and apparatus failures cannot be conflated."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: RunStatus
    config: RuntimeConfig
    request: ResearchRequest
    final_text: str | None = None
    structured_response: Any = None
    trace: tuple[TraceEvent, ...] = ()
    metrics: RunMetrics = Field(default_factory=RunMetrics)
    failure: ApparatusFailure | None = None
    invocation_started: bool = False
    terminal_phase: TerminalPhase = TerminalPhase.NOT_STARTED
    raw_final_assistant_content: str | None = None
    completion_provenance: CompletionProvenance = CompletionProvenance.NONE
    provider_structured_response_present: bool = False
    accounting_available: bool = False
    exception_trace: str | None = None
    model_call_traces: tuple[ModelCallTrace, ...] = ()
    provider_call_traces: tuple[ProviderCallTrace, ...] = ()

    @model_validator(mode="after")
    def _failure_matches_status(self) -> ResearchRunResult:
        if self.status is RunStatus.APPARATUS_FAILURE and self.failure is None:
            raise ValueError("apparatus_failure status requires failure")
        if self.status is not RunStatus.APPARATUS_FAILURE and self.failure is not None:
            raise ValueError("failure is only valid for apparatus_failure status")
        if not self.invocation_started and self.terminal_phase is not TerminalPhase.NOT_STARTED:
            raise ValueError("a terminal phase requires an invocation")
        if self.raw_final_assistant_content is None and self.completion_provenance in {
            CompletionProvenance.ASSISTANT_MESSAGE,
            CompletionProvenance.CALLBACK_GENERATION,
        }:
            raise ValueError("assistant completion provenance requires captured content")
        return self
