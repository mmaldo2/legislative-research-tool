"""Round 4 open-model driver: a client-side tool loop over the EXISTING lab tool surface,
sampling from a Tinker-hosted open-weights policy (plan 2026-07-05-…-round4-…-plan.md, task 1d).

The solver mirrors AgentSolver's full duck-typed surface (name/kind/policy/solve/trace_extras/
history/close) so `solve_grade_write`, `build_record`, and `ablation._run_cell` consume it
unchanged. It reuses the SDK-free seams — `lab_execute_tool` (per-call DB sessions),
`_exec_sandboxed_python` (network-none Docker), `intercept_submit` + `render_scaffolds` (pure),
`_salvage_answer`/`_map_submit_args` (answer mapping) — and adds only what a non-Claude policy
needs: rendering, sampling, tool-call parsing, and episode accounting. (Those seams are
underscore-private in lab.solvers; they are documented seams — this module is the second
consumer the messages-api path proved they support.)

IMPORT BOUNDARY (panel): `tinker` / `tinker_cookbook` are imported FUNCTION-LOCALLY only
(the `claude_agent_sdk` precedent in solvers._asolve_sdk); everything module-level is SDK-free
and hermetically testable. Deps live in lab/experiments/requirements-tinker.txt, never the
project deps; tests/test_lab/test_openmodel_driver.py imports this module under a blocked
sys.modules["tinker"] to keep the boundary a regression-tested contract.

EPISODE-OUTCOME TOTALITY (plan decision 8) — every episode ends in exactly one of:
  - result_subtype="success"           accepted submit (the literal several consumers key on)
  - "timeout"                          wall-clock fired; answer SALVAGED (accepted else rejected)
  - "error_max_turns"                  turn budget; salvaged
  - "error_malformed_exhaustion"       3 CONSECUTIVE unparseable/actionless turns; salvaged
  - "error_no_submit"                  the policy stopped cleanly without ever submitting; salvaged
                                       (an empty salvage maps to NO_ANSWER -> answerable-wrong,
                                       so a stalling policy cannot game the denominator)
  - "error_context_overflow"           the next turn cannot fit the model's context; salvaged;
                                       NEVER silent truncation (recorded tokens == experienced)
  - "sandbox_infra"/"agent_infra"      apparatus (excluded downstream, never scored)
The three new subtypes are answerable-wrong: outside _INFRA_SUBTYPES, in denominators.

GOLD-FREEDOM IS STRUCTURAL (plan decision 11): `build_initial_messages` is the ONLY place the
episode context is born, and its signature — (prompt, system_prompt, scaffold_text) — cannot
receive inst.gold / inst.params; tool schemas come from SUBMIT_SCHEMAS/RESEARCH_TOOLS (static
per-template shapes). The sentinel-gold test pins this.
"""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import Field, model_validator

from lab.harness_frame import (
    BASELINE,
    MECHANISM_ERROR_TOOL,
    HarnessConfig,
    canonical_dict,
    config_hash,
    intercept_submit,
    mechanisms_module_hash,
    render_scaffolds,
    resolve_scaffolds,
    resolve_validators,
)
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.models import ArtifactRef, AuthorityModel
from lab.solvers import (
    _AGENT_SYSTEM_PROMPT,
    NO_ANSWER,
    TEMPLATE_TOOLS,
    EvaluatorValidationError,
    _build_sandbox_inputs,
    _exec_sandboxed_python,
    _safe_err,
    _salvage_answer,
    lab_execute_tool,
    research_tool_for,
    submit_tool_for,
    validate_submit_args,
)


def mechanism_error_events(observations: Any) -> tuple[dict[str, Any], ...]:
    """Return exact retained harness-mechanism errors without changing historical fail-open flow."""

    if not isinstance(observations, list | tuple):
        return ()
    return tuple(
        copy.deepcopy(item)
        for item in observations
        if isinstance(item, dict) and item.get("tool") == MECHANISM_ERROR_TOOL
    )


if TYPE_CHECKING:
    from lab.qualification.experiment_spec import DecodingContract, LocalTokenizerAuthority

# --- spend metering (pure) -----------------------------------------------------------------------


class SpendCapExceededError(RuntimeError):
    """The per-run --max-spend halt (plan decision 12): raised LOUDLY so the cell run stops;
    overage is a named user decision by construction, never vigilance."""


@dataclass
class SpendMeter:
    """Sampling-side dollars from token counts x the pinned per-Mtok prices. Training-side spend
    never flows through the driver — tinker_runs.py owns that gate."""

    prefill_per_mtok: float
    sample_per_mtok: float
    max_spend_usd: float | None = None
    prefill_tokens: int = 0
    sampled_tokens: int = 0

    @property
    def spent_usd(self) -> float:
        return (
            self.prefill_tokens * self.prefill_per_mtok + self.sampled_tokens * self.sample_per_mtok
        ) / 1_000_000

    def charge(self, prefill: int, sampled: int) -> None:
        self.prefill_tokens += prefill
        self.sampled_tokens += sampled
        if self.max_spend_usd is not None and self.spent_usd > self.max_spend_usd:
            raise SpendCapExceededError(
                f"sampling spend ${self.spent_usd:.2f} exceeds --max-spend "
                f"${self.max_spend_usd:.2f}; halting (operator decision required)"
            )

    def assert_can_sample(self, prefill: int, max_sampled: int) -> None:
        """Conservative pre-call ceiling: reserve the entire possible sampled turn."""
        if self.max_spend_usd is None:
            return
        projected = (
            self.spent_usd
            + (prefill * self.prefill_per_mtok + max_sampled * self.sample_per_mtok) / 1_000_000
        )
        if projected > self.max_spend_usd:
            raise SpendCapExceededError(
                f"next sample could raise arm spend from ${self.spent_usd:.4f} to "
                f"${projected:.4f}, above --max-spend ${self.max_spend_usd:.4f}; "
                f"halting before the paid call"
            )


# --- renderer port (pure protocol; production adapter imports tinker-cookbook lazily) ------------


@dataclass
class ParsedTurn:
    """One sampled assistant turn, parsed. `tool_calls` = [(name, args_dict)] in order;
    `malformed` = the turn contained tool-call syntax that failed to parse; `text` = prose."""

    text: str
    tool_calls: list[tuple[str, dict]] = field(default_factory=list)
    malformed: bool = False
    raw_msg: Any = None  # the backend's native message object, replayed verbatim into history


class RendererPort(Protocol):
    """What the loop needs from a chat renderer. The production adapter wraps a tinker-cookbook
    renderer (build_generation_prompt / parse_response / tool declaration); tests inject fakes."""

    def initial_messages(self, system_text: str, tools: list[dict]) -> list[dict]: ...

    def prompt_tokens(self, messages: list[dict]) -> list[int]: ...

    def parse(self, tokens: list[int]) -> ParsedTurn: ...

    def tool_result_message(self, name: str, result: str) -> dict: ...

    def assistant_message(self, turn: ParsedTurn) -> dict: ...


class SampleFn(Protocol):
    """async (prompt_tokens, max_new_tokens) -> exact sampled tokens and stop reason."""

    provider_seed: int | None
    sampling_params_sha256: str

    async def __call__(
        self, prompt_tokens: list[int], max_new_tokens: int
    ) -> ProviderSampleResponse: ...


@dataclass(frozen=True)
class ProviderSampleResponse:
    tokens: tuple[int, ...]
    stop_reason: Literal["stop", "length"]
    provider_seed: int | None
    sampling_params_sha256: str | None
    actual_model_identity: str
    actual_adapter_path: str | None
    adapter_binding_sha256: str | None
    backend_identity: Literal["tinker"] = "tinker"

    def __post_init__(self) -> None:
        if any(token < 0 for token in self.tokens):
            raise ValueError("sampled token ids must be nonnegative")
        if self.provider_seed is not None and self.provider_seed < 0:
            raise ValueError("provider seed must be nonnegative")
        if self.sampling_params_sha256 is None or len(self.sampling_params_sha256) != 64:
            raise ValueError("sampling parameter digest must be a full SHA-256")
        if (self.actual_adapter_path is None) != (self.adapter_binding_sha256 is None):
            raise ValueError("adapter path and binding digest must be jointly present or absent")
        if self.adapter_binding_sha256 is not None and len(self.adapter_binding_sha256) != 64:
            raise ValueError("adapter binding digest must be a full SHA-256")


ProviderTerminalSubtype = Literal[
    "success",
    "timeout",
    "error_max_turns",
    "error_malformed_exhaustion",
    "error_no_submit",
    "error_context_overflow",
    "sandbox_infra",
    "agent_infra",
]


@dataclass(frozen=True)
class ProviderCallObservation:
    """One locally observed sample invocation.

    The Tinker response does not expose a provider request id or provider-created
    timestamp.  These identifiers and timestamps are therefore explicitly local,
    and the sampled-token receipt is the only response authority.
    """

    local_episode_id: str
    request_envelope_sha256: str
    provider_seed: int | None
    sampling_params_sha256: str | None
    actual_model_identity: str
    actual_adapter_path: str | None
    adapter_binding_sha256: str | None
    backend_identity: Literal["tinker"]
    local_call_id: str
    turn_index: int
    local_dispatched_at: str
    local_received_at: str
    prompt_token_count: int
    sampled_token_count: int
    spend_usd: Decimal | None
    result: Literal["response", "truncated_response", "apparatus_failure"]
    provider_turn: ProviderTurnEvidence | None
    stop_reason: Literal["stop", "length"] | None = None
    error_type: str | None = None


class ProviderCallSink(Protocol):
    def __call__(self, observation: ProviderCallObservation) -> None: ...


class ProviderTurnEvidenceError(ValueError):
    """Provider-turn receipts cannot authenticate the persisted normalized stream."""


class ProviderToolResultEvidence(AuthorityModel):
    """One exact model-visible local result following a sampled assistant turn."""

    kind: Literal["tool_result", "parse_error"]
    name: str = Field(min_length=1)
    content: str


class ProviderTurnEvidence(AuthorityModel):
    """Exact sampled-token and model-visible-result receipt for one paid provider turn."""

    schema_version: Literal["openmodel-provider-turn/v1"] = "openmodel-provider-turn/v1"
    local_episode_id: str = Field(min_length=1)
    request_envelope_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    turn_index: int = Field(ge=0)
    prompt_tokens: tuple[int, ...]
    sampled_tokens: tuple[int, ...]
    stop_reason: Literal["stop", "length"]
    provider_seed: int = Field(ge=0, le=2**32 - 1)
    sampling_params_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    actual_model_identity: str = Field(min_length=1)
    actual_adapter_path: str | None = None
    adapter_binding_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    backend_identity: Literal["tinker"] = "tinker"
    model_visible_tool_results: tuple[ProviderToolResultEvidence, ...]
    turn_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    def digest_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"turn_sha256"})

    @classmethod
    def create(
        cls,
        *,
        local_episode_id: str,
        request_envelope_sha256: str,
        turn_index: int,
        prompt_tokens: list[int] | tuple[int, ...],
        sampled_tokens: list[int] | tuple[int, ...],
        stop_reason: Literal["stop", "length"],
        provider_seed: int,
        sampling_params_sha256: str,
        actual_model_identity: str,
        actual_adapter_path: str | None,
        adapter_binding_sha256: str | None,
        model_visible_tool_results: (
            list[ProviderToolResultEvidence] | tuple[ProviderToolResultEvidence, ...]
        ),
    ) -> ProviderTurnEvidence:
        payload = {
            "schema_version": "openmodel-provider-turn/v1",
            "local_episode_id": local_episode_id,
            "request_envelope_sha256": request_envelope_sha256,
            "turn_index": turn_index,
            "prompt_tokens": tuple(prompt_tokens),
            "sampled_tokens": tuple(sampled_tokens),
            "stop_reason": stop_reason,
            "provider_seed": provider_seed,
            "sampling_params_sha256": sampling_params_sha256,
            "actual_model_identity": actual_model_identity,
            "actual_adapter_path": actual_adapter_path,
            "adapter_binding_sha256": adapter_binding_sha256,
            "backend_identity": "tinker",
            "model_visible_tool_results": tuple(model_visible_tool_results),
        }
        return cls(**payload, turn_sha256=sha256_digest(payload))

    @model_validator(mode="after")
    def _self_authenticating(self):
        if any(token < 0 for token in (*self.prompt_tokens, *self.sampled_tokens)):
            raise ValueError("provider token ids must be nonnegative integers")
        if self.turn_sha256 != sha256_digest(self.digest_payload()):
            raise ValueError("provider turn digest differs from its exact token receipt")
        return self


class ProviderEpisodeEvidence(AuthorityModel):
    """Exact episode envelope over request identity and replayable model interactions."""

    schema_version: Literal["openmodel-provider-episode/v1"] = "openmodel-provider-episode/v1"
    local_episode_id: str = Field(min_length=1)
    schedule_position: int = Field(ge=0)
    request_envelope_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_initial_messages: tuple[dict[str, Any], ...]
    provider_turn_artifacts: tuple[ArtifactRef, ...]
    normalized_message_stream_artifact: ArtifactRef
    terminal_subtype: ProviderTerminalSubtype
    episode_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    def digest_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"episode_sha256"})

    @classmethod
    def create(
        cls,
        *,
        local_episode_id: str,
        schedule_position: int,
        request_envelope_sha256: str,
        provider_initial_messages: list[dict] | tuple[dict[str, Any], ...],
        provider_turn_artifacts: list[ArtifactRef] | tuple[ArtifactRef, ...],
        normalized_message_stream_artifact: ArtifactRef,
        terminal_subtype: ProviderTerminalSubtype,
    ) -> ProviderEpisodeEvidence:
        payload = {
            "schema_version": "openmodel-provider-episode/v1",
            "local_episode_id": local_episode_id,
            "schedule_position": schedule_position,
            "request_envelope_sha256": request_envelope_sha256,
            "provider_initial_messages": tuple(copy.deepcopy(provider_initial_messages)),
            "provider_turn_artifacts": tuple(provider_turn_artifacts),
            "normalized_message_stream_artifact": normalized_message_stream_artifact,
            "terminal_subtype": terminal_subtype,
        }
        return cls(**payload, episode_sha256=sha256_digest(payload))

    @model_validator(mode="after")
    def _self_authenticating(self):
        if not self.provider_initial_messages:
            raise ValueError("provider episode requires exact nonempty initial messages")
        if not self.provider_turn_artifacts:
            raise ValueError("provider episode requires at least one provider-turn artifact")
        refs = (*self.provider_turn_artifacts, self.normalized_message_stream_artifact)
        for ref in refs:
            if ref.size_bytes is None or ref.size_bytes <= 0:
                raise ValueError("provider episode artifacts must bind nonempty bytes")
        if len({ref.sha256 for ref in refs}) != len(refs):
            raise ValueError("provider episode artifact roles must bind distinct objects")
        if self.episode_sha256 != sha256_digest(self.digest_payload()):
            raise ValueError("provider episode digest differs from its exact evidence envelope")
        return self


def _normalized_assistant_message(turn: ParsedTurn, *, turn_number: int) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if turn.text:
        content.append({"type": "text", "text": turn.text})
    for index, (name, args) in enumerate(turn.tool_calls):
        content.append(
            {
                "type": "tool_call",
                "id": f"t{turn_number}-{index}",
                "name": name,
                "arguments": dict(args),
            }
        )
    return {"role": "assistant", "content": content}


def rederive_normalized_message_stream(
    renderer: RendererPort,
    provider_turns: tuple[ProviderTurnEvidence, ...] | list[ProviderTurnEvidence],
    *,
    initial_messages: list[dict],
    expected_turn_count: int,
    expected_message_stream: list[dict] | tuple[dict, ...] | None = None,
) -> list[dict[str, Any]]:
    """Reparse exact sampled tokens and reconstruct the persisted normalized message stream."""

    turns = tuple(provider_turns)
    if expected_turn_count < 1 or len(turns) != expected_turn_count:
        raise ProviderTurnEvidenceError(
            "provider turn receipt count differs from the execution-ledger count"
        )
    if tuple(item.turn_index for item in turns) != tuple(range(expected_turn_count)):
        raise ProviderTurnEvidenceError("provider turn receipts are reordered or duplicated")

    messages = copy.deepcopy(initial_messages)
    stream: list[dict[str, Any]] = []
    for item in turns:
        item = ProviderTurnEvidence.model_validate(item)
        if tuple(renderer.prompt_tokens(messages)) != item.prompt_tokens:
            raise ProviderTurnEvidenceError(
                "provider prompt tokens differ from deterministic prior-message replay"
            )
        parsed = renderer.parse(list(item.sampled_tokens))
        results = item.model_visible_tool_results
        call_names = tuple(name for name, _args in parsed.tool_calls)
        if call_names:
            if (
                len(results) != len(call_names)
                or any(result.kind != "tool_result" for result in results)
                or tuple(result.name for result in results) != call_names
            ):
                raise ProviderTurnEvidenceError(
                    "provider turn tool-result names or cardinality differ from parsed calls"
                )
        elif results and (
            len(results) != 1
            or results[0].kind != "parse_error"
            or results[0].name != "parse_error"
            or results[0].content != _MALFORMED_FEEDBACK
        ):
            raise ProviderTurnEvidenceError(
                "actionless provider turn has a noncanonical parse-error result"
            )
        stream.append(_normalized_assistant_message(parsed, turn_number=item.turn_index + 1))
        messages.append(renderer.assistant_message(parsed))
        for result in results:
            stream.append({"role": "tool", "content": result.content})
            messages.append(renderer.tool_result_message(result.name, result.content))
    if expected_message_stream is not None and stream != list(expected_message_stream):
        raise ProviderTurnEvidenceError(
            "normalized message stream differs from deterministic provider-turn replay"
        )
    return stream


# --- context assembly (STRUCTURAL gold-freedom: this signature cannot receive gold/params) --------


def build_initial_messages(
    renderer: RendererPort,
    *,
    prompt: str,
    system_prompt: str,
    scaffold_text: str,
    tools: list[dict],
) -> list[dict]:
    """The ONLY birthplace of an episode's context. Takes the instance PROMPT (public text), the
    static system prompt, the scaffold text (template-keyed static, gold-leak-proof by round-3
    construction), and the static per-template tool schemas — structurally nothing else."""
    system_text = system_prompt + "\n\n" + scaffold_text if scaffold_text else system_prompt
    msgs = renderer.initial_messages(system_text, tools)
    return [*msgs, {"role": "user", "content": prompt}]


_MALFORMED_FEEDBACK = (
    "Your last message contained no valid tool call. Emit exactly one well-formed tool call "
    "(or submit_answer to finish); do not answer in prose."
)
_MAX_CONSECUTIVE_MALFORMED = 3


def _utc_now() -> datetime:
    """Local UTC clock source; provider-side time is never implied by this value."""

    return datetime.now(UTC)


def coerce_args_to_schema(args: dict, schema: dict) -> dict:
    """Small-model robustness (probe finding, 2026-07-05): Qwen3.5-4B passes `congress: 118`
    (int) where the schema says string — the product handler forwards it verbatim and the SQL
    layer type-errors, so the model loops on an error result. Coerce scalars to the schema's
    declared type BEFORE dispatch: int/float/bool -> str where "string"; digit-strings -> int
    where "integer". TOTAL (never raises, unknown keys pass through untouched); applied to
    product tools only — submit_answer args keep grade-time coercion semantics untouched."""
    props = (schema or {}).get("properties") or {}
    out = dict(args or {})
    for key, spec in props.items():
        if key not in out or out[key] is None:
            continue
        want, val = spec.get("type"), out[key]
        if want == "string" and isinstance(val, int | float | bool):
            out[key] = str(val).lower() if isinstance(val, bool) else str(val)
        elif want == "integer" and isinstance(val, str):
            try:
                out[key] = int(val.strip())
            except ValueError:
                pass  # leave it; the tool's own validation reports to the agent
    return out


class OpenModelSolver:
    """The non-Claude policy solver: same duck-typed surface as AgentSolver, client-side loop.

    `sample_fn`/`renderer` are injectable (hermetic tests); production resolves them lazily from
    Tinker + tinker-cookbook via `_build_tinker_backend` (function-local imports). `model` is the
    Tinker base-model id; `adapter_path` (a tinker:// sampler path) selects a trained checkpoint
    and `adapter_id` is its short attribution tag (None = base model)."""

    name = "openmodel"
    kind = "agent"

    def __init__(
        self,
        *,
        model: str,
        renderer: RendererPort | None = None,
        sample_fn: SampleFn | None = None,
        adapter_path: str | None = None,
        adapter_id: str | None = None,
        context_limit: int = 32768,
        max_new_tokens: int = 2048,
        temperature: float = 0.7,
        top_p: float = 0.95,
        max_turns: int = 14,
        timeout_s: float | None = None,
        max_spend_usd: float | None = None,
        spend_meter: SpendMeter | None = None,
        prefill_per_mtok: float = 0.0,
        sample_per_mtok: float = 0.0,
        system_prompt: str | None = None,
        harness_config: HarnessConfig | None = None,
        admission_controller=None,
        admission_decision=None,
        spend_reserve_fn=None,
        spend_commit_fn=None,
        local_episode_id: str | None = None,
        request_envelope_sha256: str | None = None,
        provider_call_sink: ProviderCallSink | None = None,
        provider_seed: int | None = None,
        pinned_prefill_per_mtok: Decimal | None = None,
        pinned_sample_per_mtok: Decimal | None = None,
        tokenizer_authority: LocalTokenizerAuthority | None = None,
        repository_root: Path | None = None,
        adapter_binding_sha256: str | None = None,
        effective_model_identity: str | None = None,
        frozen_decoding_authority: DecodingContract | None = None,
        _production_tool_dispatcher=None,
        _production_factory_token=None,
        _gate2_guard=None,
        _gate2_factory_token=None,
        _gate2_tool_dispatcher=None,
    ):
        from lab.qualification.admission import AdmissionPurpose

        production_admission = (
            getattr(getattr(admission_decision, "request", None), "execution_mode", None)
            is not None
            and getattr(admission_decision.request.execution_mode, "value", None) == "production"
        )
        self._production_admission = production_admission
        if production_admission and (
            _production_factory_token is not _ROUND6_PRODUCTION_FACTORY_TOKEN
            or renderer is not None
            or sample_fn is not None
            or frozen_decoding_authority is None
            or _production_tool_dispatcher is None
        ):
            raise ValueError(
                "production Round-6 solver requires the private admitted backend factory"
            )
        if not production_admission and (
            _production_tool_dispatcher is not None or frozen_decoding_authority is not None
        ):
            raise ValueError("production authorities are forbidden outside production")
        if _gate2_guard is not None:
            if _gate2_factory_token is not _U8B_GATE2_OPENMODEL_FACTORY_TOKEN:
                raise ValueError("Gate 2 provider authority requires the private factory")
            if (
                production_admission
                or admission_controller is not None
                or admission_decision is not None
            ):
                raise ValueError("Gate 2 authority cannot be combined with another admission path")
            if renderer is None or sample_fn is None:
                raise ValueError("Gate 2 requires its prospectively bound renderer and sampler")
            if not callable(_gate2_tool_dispatcher):
                raise ValueError("Gate 2 requires its frozen-tool dispatcher")
        elif _gate2_tool_dispatcher is not None:
            raise ValueError("Gate 2 tool dispatcher requires its authenticated guard")
        self._admission_purpose = getattr(
            getattr(admission_decision, "request", None),
            "purpose",
            AdmissionPurpose.PAID_EVALUATION,
        )
        if admission_controller is not None or admission_decision is not None:
            from lab.qualification.admission import (
                enforce_runtime_component_subset,
            )
            from lab.qualification.models import ComponentKind

            actual = {
                ComponentKind.BACKEND: {"tinker"},
                ComponentKind.TOOL_SURFACE: {"ours"},
                ComponentKind.HARNESS_CONFIG: {
                    (harness_config if harness_config is not None else BASELINE).config_id
                },
                ComponentKind.MODEL: {model},
                **({ComponentKind.MODEL_ADAPTER: {adapter_id}} if adapter_id is not None else {}),
            }
            admission_decision = enforce_runtime_component_subset(
                admission_controller,
                admission_decision,
                purpose=self._admission_purpose,
                actual=actual,
            )
        self.model = model
        self.adapter_path = adapter_path
        self.adapter_id = adapter_id
        self.context_limit = context_limit
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.max_turns = max_turns
        self.timeout_s = timeout_s
        self.system_prompt = system_prompt or _AGENT_SYSTEM_PROMPT
        self.harness_config = harness_config if harness_config is not None else BASELINE
        self._validators = resolve_validators(self.harness_config)
        self._scaffolds = resolve_scaffolds(self.harness_config)
        self._mechanisms_module_hash = mechanisms_module_hash()
        if spend_meter is not None:
            expected = (prefill_per_mtok, sample_per_mtok, max_spend_usd)
            actual = (
                spend_meter.prefill_per_mtok,
                spend_meter.sample_per_mtok,
                spend_meter.max_spend_usd,
            )
            if actual != expected:
                raise ValueError(f"shared spend meter mismatch: {actual!r} != {expected!r}")
            self.meter = spend_meter
        else:
            self.meter = SpendMeter(prefill_per_mtok, sample_per_mtok, max_spend_usd)
        self._renderer = renderer
        self._sample_fn = sample_fn
        self.trace_extras: dict | None = None
        self.history: list[dict] = []
        self._runner: asyncio.Runner | None = None
        self._admission_controller = admission_controller
        self._admission_decision = admission_decision
        self._gate2_guard = _gate2_guard
        self._gate2_tool_dispatcher = _gate2_tool_dispatcher
        self._spend_reserve_fn = spend_reserve_fn
        self._spend_commit_fn = spend_commit_fn
        if provider_call_sink is not None and not local_episode_id:
            raise ValueError("provider-call recording requires an explicit local episode id")
        if provider_call_sink is not None:
            if pinned_prefill_per_mtok is None or pinned_sample_per_mtok is None:
                raise ValueError("provider-call recording requires exact spec-pinned tariffs")
            if (
                Decimal(str(prefill_per_mtok)) != pinned_prefill_per_mtok
                or Decimal(str(sample_per_mtok)) != pinned_sample_per_mtok
                or pinned_prefill_per_mtok <= 0
                or pinned_sample_per_mtok <= 0
            ):
                raise ValueError("operational spend meter differs from spec-pinned tariffs")
        if provider_seed is not None and provider_seed < 0:
            raise ValueError("provider seed must be a nonnegative request-authority value")
        self._local_episode_id = local_episode_id
        self._request_envelope_sha256 = request_envelope_sha256
        self._provider_call_sink = provider_call_sink
        self._provider_seed = provider_seed
        self._pinned_prefill_per_mtok = pinned_prefill_per_mtok
        self._pinned_sample_per_mtok = pinned_sample_per_mtok
        self._tokenizer_authority = tokenizer_authority
        self._repository_root = repository_root
        self._adapter_binding_sha256 = adapter_binding_sha256
        self._effective_model_identity = effective_model_identity or model
        self._production_tool_dispatcher = _production_tool_dispatcher
        self._frozen_decoding_authority = frozen_decoding_authority
        self._last_local_provider_time: datetime | None = None
        strict_provider_authority = production_admission or provider_call_sink is not None
        if strict_provider_authority and (
            (self.adapter_path is None) != (self._adapter_binding_sha256 is None)
        ):
            raise ValueError("adapter path and binding digest must be jointly present or absent")
        if (
            strict_provider_authority
            and self.adapter_path is not None
            and effective_model_identity is None
        ):
            raise ValueError("candidate sampling requires immutable effective model identity")
        # per-episode token fidelity ledger: [(prompt_tokens_sent, sampled_tokens)] per turn —
        # the in-driver assertion (identity vs the ModelInput actually sent) reads this; Phase-5
        # sidecar persistence will serialize it.
        self._episode_tokens: list[tuple[list[int], list[int]]] = []

    # -- attribution (JSON scalars only; adapter_id is the round-4 _cell_key fifth component) -----
    @property
    def policy(self) -> dict:
        return {
            "name": self.name,
            "backend": "tinker",
            "surface": "ours",
            "model": self.model,
            "adapter_id": self.adapter_id,
            # seam-audit H2: the WEIGHTS actually sampled, bound into every row — an
            # id/path mismatch is detectable from artifacts, not just from the invoking
            # script's argv (the r5teach1 label class, one artifact downstream).
            "adapter_path": self.adapter_path,
            "system_prompt_id": "lab_family1_v1",
            "think_policy": "disabled",
            "decoding": f"T={self.temperature},top_p={self.top_p}",
            "harness_config": {
                "config_id": self.harness_config.config_id,
                **canonical_dict(self.harness_config),
            },
            "harness_config_hash": config_hash(self.harness_config),
            "mechanisms_module_hash": self._mechanisms_module_hash,
        }

    def _backend(self) -> tuple[RendererPort, SampleFn]:
        if self._renderer is None or self._sample_fn is None:
            from lab.qualification.admission import enforce_admission

            enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=self._admission_purpose,
            )
            if self._production_admission:
                self._renderer, self._sample_fn = _build_tinker_backend(
                    self.model,
                    adapter_path=self.adapter_path,
                    max_new_tokens=self.max_new_tokens,
                    temperature=self.temperature,
                    top_p=self.top_p,
                    admission_controller=self._admission_controller,
                    admission_decision=self._admission_decision,
                    provider_seed=self._provider_seed,
                    admission_purpose=self._admission_purpose,
                    tokenizer_authority=self._tokenizer_authority,
                    repository_root=self._repository_root,
                    adapter_binding_sha256=self._adapter_binding_sha256,
                    effective_model_identity=self._effective_model_identity,
                    context_limit=self.context_limit,
                    frozen_decoding_authority=self._frozen_decoding_authority,
                )
            else:
                self._renderer, self._sample_fn = _build_legacy_tinker_backend(
                    self.model,
                    adapter_path=self.adapter_path,
                    max_new_tokens=self.max_new_tokens,
                    temperature=self.temperature,
                    top_p=self.top_p,
                    admission_controller=self._admission_controller,
                    admission_decision=self._admission_decision,
                    admission_purpose=self._admission_purpose,
                )
        return self._renderer, self._sample_fn

    def solve(self, inst):
        if self._runner is None:
            self._runner = asyncio.Runner()
        answer, extras = self._runner.run(self._asolve(inst))
        self.trace_extras = extras
        self.history.append(
            {
                "instance_id": inst.instance_id,
                "is_refusal": inst.is_refusal,
                "retrieved": any(
                    o.get("tool") not in (None, "submit_answer")
                    for o in extras.get("trajectory", [])
                ),
                "errored": str(extras.get("raw", "")).startswith("<agent error:"),
                "result_subtype": extras.get("result_subtype"),
            }
        )
        return answer

    async def _asolve(self, inst):
        strict_provider_authority = (
            self._production_admission or self._provider_call_sink is not None
        )
        record_provider_evidence = strict_provider_authority or (
            self._local_episode_id is not None
            and self._request_envelope_sha256 is not None
            and self._provider_seed is not None
        )
        if strict_provider_authority and (
            not self._local_episode_id
            or not self._request_envelope_sha256
            or self._provider_seed is None
        ):
            raise ValueError(
                "provider sampling requires exact episode, request, and seed authority"
            )
        renderer, sample_fn = self._backend()
        observations: list[dict] = []
        submit_box: list[dict] = []
        rejected_submits: list[dict] = []
        # Round 5 (plan D10): full-fidelity message stream for SELF-DISTILLATION — the same
        # sidecar shape solvers._asolve_sdk records (assistant turns as typed content parts +
        # tool results in order), consumed by sft_corpus.stream_to_messages. Published via
        # _extras, the single exit choke point (the round-4 clean-exit-missing-key bug is
        # structurally unreachable here). Arguments are the POLICY'S OWN (pre-coercion) —
        # demonstrations teach what the policy emitted, not what dispatch repaired.
        message_stream: list[dict] = []
        provider_turns: list[ProviderTurnEvidence] = []
        self._episode_tokens = []
        deadline = None if self.timeout_s is None else time.monotonic() + self.timeout_s

        scaffold_text, scaffold_events = render_scaffolds(self._scaffolds, inst.template_id)
        observations.extend(scaffold_events)
        tools = [research_tool_for(n) for n in TEMPLATE_TOOLS[inst.template_id]]
        tools.append(_RUN_PYTHON_TOOL_DEF)
        tools.append(submit_tool_for(inst.template_id))
        # schema map for pre-dispatch arg coercion (probe finding: int-for-string type errors).
        tool_schemas = {t["name"]: t["input_schema"] for t in tools}
        # PER-EPISODE accounting (smoke finding, 2026-07-05): the meter is per-SOLVER
        # (cumulative — that's what the --max-spend cap must see), but extras must report THIS
        # episode's tokens/cost, else every row after a solver's first carries inflated values.
        ep_prefill0 = self.meter.prefill_tokens
        ep_sampled0 = self.meter.sampled_tokens
        ep_spent0 = self.meter.spent_usd
        messages = build_initial_messages(
            renderer,
            prompt=inst.prompt,  # PROMPT ONLY — never inst.params / inst.gold (structural)
            system_prompt=self.system_prompt,
            scaffold_text=scaffold_text,
            tools=tools,
        )
        provider_initial_messages = copy.deepcopy(messages)

        started = time.monotonic()
        text_parts: list[str] = []
        sandbox_files: dict[str, str] = {}
        consecutive_malformed = 0
        streak_malformed = False

        def _extras(subtype: str) -> dict:
            return {
                "trajectory": observations,
                "message_stream": message_stream,
                "provider_initial_messages": provider_initial_messages,
                "provider_turns": [item.model_dump(mode="json") for item in provider_turns],
                "raw": "\n".join(text_parts),
                "latency_ms": (time.monotonic() - started) * 1000,
                "input_tokens": self.meter.prefill_tokens - ep_prefill0,
                "output_tokens": self.meter.sampled_tokens - ep_sampled0,
                "cost": round(self.meter.spent_usd - ep_spent0, 6),
                "result_subtype": (
                    "sandbox_infra"
                    if any(o.get("error_kind") == "sandbox_infra" for o in observations)
                    else subtype
                ),
            }

        def _salvaged(subtype: str):
            answer = _salvage_answer(
                submit_box, rejected_submits, grader=inst.grader, template_id=inst.template_id
            )
            return answer, _extras(subtype)

        def _record_provider_turn(
            prompt_tokens: list[int],
            sampled_tokens: list[int],
            stop_reason: str,
            provider_seed: int,
            sampling_params_sha256: str,
            response: ProviderSampleResponse,
            tool_results: list[ProviderToolResultEvidence],
            *,
            local_dispatched_at: str,
            local_received_at: str,
            result: Literal["response", "truncated_response"] = "response",
        ) -> None:
            if not record_provider_evidence:
                return
            assert self._local_episode_id is not None
            assert self._request_envelope_sha256 is not None
            assert self._provider_seed is not None
            turn_index = len(provider_turns)
            evidence = ProviderTurnEvidence.create(
                local_episode_id=self._local_episode_id,
                request_envelope_sha256=self._request_envelope_sha256,
                turn_index=turn_index,
                prompt_tokens=prompt_tokens,
                sampled_tokens=sampled_tokens,
                stop_reason=stop_reason,
                provider_seed=provider_seed,
                sampling_params_sha256=sampling_params_sha256,
                actual_model_identity=response.actual_model_identity,
                actual_adapter_path=response.actual_adapter_path,
                adapter_binding_sha256=response.adapter_binding_sha256,
                model_visible_tool_results=tool_results,
            )
            if self._provider_call_sink is not None:
                assert self._local_episode_id is not None
                self._provider_call_sink(
                    ProviderCallObservation(
                        local_episode_id=self._local_episode_id,
                        request_envelope_sha256=self._request_envelope_sha256,
                        provider_seed=provider_seed,
                        sampling_params_sha256=sampling_params_sha256,
                        actual_model_identity=response.actual_model_identity,
                        actual_adapter_path=response.actual_adapter_path,
                        adapter_binding_sha256=response.adapter_binding_sha256,
                        backend_identity=response.backend_identity,
                        local_call_id=f"{self._local_episode_id}:turn:{turn_index}",
                        turn_index=turn_index,
                        local_dispatched_at=local_dispatched_at,
                        local_received_at=local_received_at,
                        prompt_token_count=len(prompt_tokens),
                        sampled_token_count=len(sampled_tokens),
                        spend_usd=(
                            Decimal(len(prompt_tokens)) * self._pinned_prefill_per_mtok
                            + Decimal(len(sampled_tokens)) * self._pinned_sample_per_mtok
                        )
                        / Decimal(1_000_000),
                        result="truncated_response" if stop_reason == "length" else result,
                        provider_turn=evidence,
                        stop_reason=stop_reason,
                    )
                )
            provider_turns.append(evidence)
            # A production reservation is a conservative liability until the exact call
            # disposition above is durable.  Never clear it merely because a response arrived.
            if self._spend_commit_fn is not None:
                self._spend_commit_fn(reservation_id, len(sampled_tokens))

        def _record_provider_failure(
            *,
            turn_index: int,
            prompt_tokens: list[int],
            local_dispatched_at: str,
            local_received_at: str,
            provider_seed: int,
            sampling_params_sha256: str,
            exc: BaseException,
        ) -> None:
            if not strict_provider_authority or self._provider_call_sink is None:
                return
            assert self._local_episode_id is not None
            self._provider_call_sink(
                ProviderCallObservation(
                    local_episode_id=self._local_episode_id,
                    request_envelope_sha256=self._request_envelope_sha256,
                    provider_seed=provider_seed,
                    sampling_params_sha256=sampling_params_sha256,
                    actual_model_identity=self._effective_model_identity,
                    actual_adapter_path=self.adapter_path,
                    adapter_binding_sha256=self._adapter_binding_sha256,
                    backend_identity="tinker",
                    local_call_id=f"{self._local_episode_id}:turn:{turn_index}",
                    turn_index=turn_index,
                    local_dispatched_at=local_dispatched_at,
                    local_received_at=local_received_at,
                    prompt_token_count=len(prompt_tokens),
                    sampled_token_count=0,
                    spend_usd=None,
                    result="apparatus_failure",
                    provider_turn=None,
                    stop_reason=None,
                    error_type=type(exc).__name__,
                )
            )

        for _turn in range(self.max_turns):
            if deadline is not None and time.monotonic() >= deadline:
                return _salvaged("timeout")
            prompt_tokens = renderer.prompt_tokens(messages)
            if len(prompt_tokens) + self.max_new_tokens > self.context_limit:
                # terminal, NEVER silent truncation: recorded tokens == experienced tokens.
                return _salvaged("error_context_overflow")
            self.meter.assert_can_sample(len(prompt_tokens), self.max_new_tokens)
            # The sampler is injectable, but the admission boundary is not.  Revalidate at the
            # last synchronous seam before every potentially paid request so an injected sampler
            # cannot bypass qualification and a suspension between turns stops loudly before
            # provider interaction or spend-meter movement.
            from lab.qualification.admission import AdmissionDeniedError, enforce_admission

            if self._gate2_guard is not None:
                self._gate2_guard.revalidate_before_provider()
            else:
                enforce_admission(
                    self._admission_controller,
                    self._admission_decision,
                    purpose=self._admission_purpose,
                )
            reservation_id = (
                self._spend_reserve_fn(len(prompt_tokens), self.max_new_tokens)
                if self._spend_reserve_fn is not None
                else None
            )
            remaining = None if deadline is None else max(deadline - time.monotonic(), 1.0)
            configured_seed = getattr(sample_fn, "provider_seed", None)
            sampling_params_sha256 = getattr(sample_fn, "sampling_params_sha256", None)
            if record_provider_evidence and (
                configured_seed != self._provider_seed
                or not isinstance(sampling_params_sha256, str)
            ):
                raise ValueError("sample port differs from request seed/config authority")
            call_dispatched_at = self._next_local_provider_timestamp()
            try:
                if remaining is not None:
                    sampled_response = await asyncio.wait_for(
                        sample_fn(prompt_tokens, self.max_new_tokens), timeout=remaining
                    )
                else:
                    sampled_response = await sample_fn(prompt_tokens, self.max_new_tokens)
                call_received_at = self._next_local_provider_timestamp()
            except TimeoutError as exc:
                _record_provider_failure(
                    turn_index=len(provider_turns),
                    prompt_tokens=prompt_tokens,
                    local_dispatched_at=call_dispatched_at,
                    local_received_at=self._next_local_provider_timestamp(),
                    provider_seed=configured_seed,
                    sampling_params_sha256=sampling_params_sha256,
                    exc=exc,
                )
                return _salvaged("timeout")
            except SpendCapExceededError:
                raise  # LOUD halt: the operator decides; never absorbed into a subtype
            except AdmissionDeniedError:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — sampling API failure = apparatus
                _record_provider_failure(
                    turn_index=len(provider_turns),
                    prompt_tokens=prompt_tokens,
                    local_dispatched_at=call_dispatched_at,
                    local_received_at=self._next_local_provider_timestamp(),
                    provider_seed=configured_seed,
                    sampling_params_sha256=sampling_params_sha256,
                    exc=exc,
                )
                text_parts.append(_safe_err(exc))
                return NO_ANSWER, _extras("agent_infra")
            if record_provider_evidence:
                if not isinstance(sampled_response, ProviderSampleResponse):
                    raise TypeError("sample port omitted the exact provider stop reason")
                sampled_tokens = list(sampled_response.tokens)
                stop_reason = sampled_response.stop_reason
                if (
                    sampled_response.provider_seed != configured_seed
                    or sampled_response.sampling_params_sha256 != sampling_params_sha256
                    or sampled_response.actual_model_identity != self._effective_model_identity
                    or sampled_response.actual_adapter_path != self.adapter_path
                    or sampled_response.adapter_binding_sha256 != self._adapter_binding_sha256
                ):
                    raise RuntimeError(
                        "provider response differs from attempted sampling parameters"
                    )
            else:
                sampled_tokens = (
                    list(sampled_response.tokens)
                    if isinstance(sampled_response, ProviderSampleResponse)
                    else list(sampled_response)
                )
                stop_reason = (
                    sampled_response.stop_reason
                    if isinstance(sampled_response, ProviderSampleResponse)
                    else "stop"
                )
                if self._spend_commit_fn is not None:
                    self._spend_commit_fn(reservation_id, len(sampled_tokens))
            self.meter.charge(len(prompt_tokens), len(sampled_tokens))
            # token-fidelity ledger: exactly what was sent + exactly what came back, per turn.
            self._episode_tokens.append((list(prompt_tokens), sampled_tokens))
            try:
                turn = renderer.parse(sampled_tokens)
            except Exception:
                # Parsing is local apparatus work after a successful paid response and spend
                # commit. Preserve the exact response receipt before failing the run loudly.
                _record_provider_turn(
                    prompt_tokens,
                    sampled_tokens,
                    stop_reason,
                    configured_seed,
                    sampling_params_sha256,
                    sampled_response,
                    [],
                    local_dispatched_at=call_dispatched_at,
                    local_received_at=call_received_at,
                )
                raise
            turn_results: list[ProviderToolResultEvidence] = []
            if turn.text:
                text_parts.append(turn.text)
            messages.append(renderer.assistant_message(turn))
            message_stream.append(
                _normalized_assistant_message(turn, turn_number=len(self._episode_tokens))
            )

            if self._gate2_guard is not None and turn.malformed:
                _record_provider_turn(
                    prompt_tokens,
                    sampled_tokens,
                    stop_reason,
                    configured_seed,
                    sampling_params_sha256,
                    sampled_response,
                    turn_results,
                    local_dispatched_at=call_dispatched_at,
                    local_received_at=call_received_at,
                )
                raise RuntimeError("Gate 2 received malformed Tinker provider output")

            if not turn.tool_calls:
                # an ACTIONLESS turn (malformed tool-call syntax, prose-only, or empty): nudge
                # with structured feedback and count the streak; a policy that cannot produce a
                # well-formed call after _MAX consecutive nudges ends as malformed-exhaustion,
                # one that keeps stopping cleanly without acting ends as no-submit — both
                # answerable-wrong, both distinct guardrail metrics (plan decision 8).
                consecutive_malformed += 1
                streak_malformed = streak_malformed or turn.malformed
                if consecutive_malformed >= _MAX_CONSECUTIVE_MALFORMED:
                    _record_provider_turn(
                        prompt_tokens,
                        sampled_tokens,
                        stop_reason,
                        configured_seed,
                        sampling_params_sha256,
                        sampled_response,
                        turn_results,
                        local_dispatched_at=call_dispatched_at,
                        local_received_at=call_received_at,
                    )
                    return _salvaged(
                        "error_malformed_exhaustion" if streak_malformed else "error_no_submit"
                    )
                messages.append(renderer.tool_result_message("parse_error", _MALFORMED_FEEDBACK))
                message_stream.append({"role": "tool", "content": _MALFORMED_FEEDBACK})
                turn_results.append(
                    ProviderToolResultEvidence(
                        kind="parse_error", name="parse_error", content=_MALFORMED_FEEDBACK
                    )
                )
                _record_provider_turn(
                    prompt_tokens,
                    sampled_tokens,
                    stop_reason,
                    configured_seed,
                    sampling_params_sha256,
                    sampled_response,
                    turn_results,
                    local_dispatched_at=call_dispatched_at,
                    local_received_at=call_received_at,
                )
                continue
            consecutive_malformed = 0
            streak_malformed = False
            for name, args in turn.tool_calls:
                if name == "submit_answer":
                    # REV 5.3 S3: structural validation BEFORE any acknowledgement (the SDK
                    # handler's twin) — malformed submissions reject back to the policy.
                    invalid = validate_submit_args(inst.template_id, inst.grader, dict(args))
                    if invalid is not None:
                        rejected_submits.append(dict(args))
                        observations.append(
                            {"tool": "submit_answer", "arguments": dict(args), "result": invalid}
                        )
                        messages.append(renderer.tool_result_message(name, invalid))
                        message_stream.append({"role": "tool", "content": invalid})
                        turn_results.append(
                            ProviderToolResultEvidence(
                                kind="tool_result", name=name, content=invalid
                            )
                        )
                        continue
                    feedback, events = intercept_submit(
                        self._validators,
                        self.harness_config.max_rejections,
                        inst.template_id,
                        dict(args),
                        observations,
                        len(rejected_submits),
                        remaining_s=None if deadline is None else deadline - time.monotonic(),
                        min_retry_headroom_s=self.harness_config.min_retry_headroom_s,
                    )
                    if feedback is not None:
                        rejected_submits.append(dict(args))  # sync, pre-await (same contract)
                        observations.extend(events)
                        observations.append(
                            {"tool": "submit_answer", "arguments": dict(args), "result": feedback}
                        )
                        messages.append(renderer.tool_result_message(name, feedback))
                        message_stream.append({"role": "tool", "content": feedback})
                        turn_results.append(
                            ProviderToolResultEvidence(
                                kind="tool_result", name=name, content=feedback
                            )
                        )
                        continue
                    observations.extend(events)
                    submit_box.append(dict(args))
                    ack = await lab_execute_tool("submit_answer", args, None, None)
                    observations.append(
                        {"tool": "submit_answer", "arguments": dict(args), "result": ack}
                    )
                    message_stream.append({"role": "tool", "content": ack})
                    turn_results.append(
                        ProviderToolResultEvidence(kind="tool_result", name=name, content=ack)
                    )
                    _record_provider_turn(
                        prompt_tokens,
                        sampled_tokens,
                        stop_reason,
                        configured_seed,
                        sampling_params_sha256,
                        sampled_response,
                        turn_results,
                        local_dispatched_at=call_dispatched_at,
                        local_received_at=call_received_at,
                    )
                    return _salvaged("success")  # accepted submit — the pinned literal
                coerced = coerce_args_to_schema(args, tool_schemas.get(name, {}))
                try:
                    result = await self._dispatch_tool(name, coerced, observations, sandbox_files)
                except Exception:
                    # A production offline-dispatch failure is apparatus, not policy behavior.
                    # Preserve the exact paid model response before allowing it to fail loudly;
                    # no synthetic tool result is made model-visible or added to the receipt.
                    _record_provider_turn(
                        prompt_tokens,
                        sampled_tokens,
                        stop_reason,
                        configured_seed,
                        sampling_params_sha256,
                        sampled_response,
                        turn_results,
                        local_dispatched_at=call_dispatched_at,
                        local_received_at=call_received_at,
                    )
                    raise
                messages.append(renderer.tool_result_message(name, result))
                message_stream.append({"role": "tool", "content": result})
                turn_results.append(
                    ProviderToolResultEvidence(kind="tool_result", name=name, content=result)
                )
            _record_provider_turn(
                prompt_tokens,
                sampled_tokens,
                stop_reason,
                configured_seed,
                sampling_params_sha256,
                sampled_response,
                turn_results,
                local_dispatched_at=call_dispatched_at,
                local_received_at=call_received_at,
            )
        return _salvaged("error_max_turns")

    def _next_local_provider_timestamp(self) -> str:
        """Return canonical whole-second local time without permitting backward movement."""

        candidate = _utc_now().replace(microsecond=0)
        if (
            self._last_local_provider_time is not None
            and candidate < self._last_local_provider_time
        ):
            candidate = self._last_local_provider_time
        self._last_local_provider_time = candidate
        return candidate.isoformat(timespec="seconds").replace("+00:00", "Z")

    async def _dispatch_tool(
        self, name: str, args: dict, observations: list, sandbox_files: dict
    ) -> str:
        if name == "run_python":
            code = (args or {}).get("code") or ""
            inputs = _build_sandbox_inputs(observations, sandbox_files)
            result = await _exec_sandboxed_python(code, inputs=inputs)
            obs = {"tool": "run_python", "arguments": {"code": code}, "result": result.text}
            if result.infra_error:
                obs["error_kind"] = "sandbox_infra"
            observations.append(obs)
            return result.text
        offline_dispatcher = self._production_tool_dispatcher or self._gate2_tool_dispatcher
        if offline_dispatcher is not None:
            result = await offline_dispatcher(name, dict(args or {}))
        else:
            try:
                from src.database import async_session_factory

                async with async_session_factory() as db:
                    result = await lab_execute_tool(name, args or {}, db, None)
            except EvaluatorValidationError:
                raise
            except Exception as exc:  # noqa: BLE001 — legacy failure is agent-visible text
                result = _safe_err(exc)
        observations.append({"tool": name, "arguments": dict(args or {}), "result": result})
        return result

    def verify_token_fidelity(self, renderer_sent: list[list[int]]) -> bool:
        """1e acceptance assertion: the per-turn prompt tokens in the ledger are IDENTICAL to the
        ModelInputs actually sent (identity, never re-tokenization of decoded text)."""
        return [t[0] for t in self._episode_tokens] == renderer_sent

    def close(self) -> None:
        if self._runner is not None:
            try:
                if self._production_tool_dispatcher is None and self._gate2_tool_dispatcher is None:
                    from src.database import engine

                    self._runner.run(engine.dispose())
            except Exception:  # noqa: BLE001 — best-effort cleanup
                pass
            self._runner.close()
            self._runner = None


# run_python's tool def for the hermes tools block (schema mirrors solvers._RUN_PYTHON_SCHEMA's
# shape without importing the @tool machinery).
_RUN_PYTHON_TOOL_DEF = {
    "name": "run_python",
    "description": (
        "Run a short Python 3 script in a sandbox (no network). Your prior tool results are "
        "mounted read-only at /sandbox/inputs/observations.json. Print what you need."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"code": {"type": "string", "description": "The Python source to run."}},
        "required": ["code"],
    },
}


_ROUND6_PRODUCTION_FACTORY_TOKEN = object()
_U8B_GATE2_OPENMODEL_FACTORY_TOKEN = object()


def _create_admitted_round6_solver(**kwargs) -> OpenModelSolver:
    """Private production factory; injected sampling ports are never accepted here."""

    if kwargs.get("renderer") is not None or kwargs.get("sample_fn") is not None:
        raise ValueError("production Round-6 factory forbids injected sampling ports")
    if kwargs.get("_production_tool_dispatcher") is None:
        raise ValueError("production Round-6 factory requires the offline tool dispatcher")
    if kwargs.get("frozen_decoding_authority") is None:
        raise ValueError("production Round-6 factory requires frozen decoding authority")
    return OpenModelSolver(
        **kwargs,
        _production_factory_token=_ROUND6_PRODUCTION_FACTORY_TOKEN,
    )


def _create_u8b_gate2_successor_openmodel_solver(
    *,
    gate2_guard: object,
    renderer: RendererPort,
    sample_fn: SampleFn,
    spend_meter: SpendMeter,
    spend_reserve_fn: Callable[..., Any],
    spend_commit_fn: Callable[..., Any],
    tool_dispatcher: Callable[..., Any],
) -> OpenModelSolver:
    """Construct the frozen self-distill policy under the successor authority only."""

    from lab.experiments.arm_registry import adapter
    from lab.experiments.round5_corpus_run import ADAPTER_ID
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_execution import (
        TINKER_PREFILL_PER_MTOK,
        TINKER_SAMPLE_PER_MTOK,
    )
    from lab.qualification.u8b_gate2_successor_execution import (
        HARD_CAP_USD,
        Gate2ProviderGuard,
    )

    if not isinstance(gate2_guard, Gate2ProviderGuard):
        raise TypeError("Gate 2 successor open-model factory requires the successor provider guard")
    actual_tariffs = (
        Decimal(str(spend_meter.prefill_per_mtok)),
        Decimal(str(spend_meter.sample_per_mtok)),
        Decimal(str(spend_meter.max_spend_usd)),
    )
    expected_tariffs = (
        TINKER_PREFILL_PER_MTOK,
        TINKER_SAMPLE_PER_MTOK,
        HARD_CAP_USD,
    )
    if actual_tariffs != expected_tariffs:
        raise ValueError("Gate 2 successor Tinker tariffs or hard cap differ from authority")
    gate2_guard.revalidate_before_provider(local_only=True)
    registered = adapter(ADAPTER_ID)
    return OpenModelSolver(
        model=registered["base_model"],
        renderer=renderer,
        sample_fn=sample_fn,
        adapter_path=registered["tinker_path"],
        adapter_id=ADAPTER_ID,
        context_limit=65_536,
        max_new_tokens=2_048,
        temperature=0.7,
        top_p=0.95,
        max_turns=20,
        timeout_s=600.0,
        max_spend_usd=spend_meter.max_spend_usd,
        spend_meter=spend_meter,
        prefill_per_mtok=spend_meter.prefill_per_mtok,
        sample_per_mtok=spend_meter.sample_per_mtok,
        harness_config=SCAFFOLD_PSGC_V1,
        spend_reserve_fn=spend_reserve_fn,
        spend_commit_fn=spend_commit_fn,
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_OPENMODEL_FACTORY_TOKEN,
        _gate2_tool_dispatcher=tool_dispatcher,
    )


def _create_u8b_gate2_v2_openmodel_solver(
    *,
    gate2_guard: object,
    renderer: RendererPort,
    sample_fn: SampleFn,
    spend_meter: SpendMeter,
    spend_reserve_fn: Callable[..., Any],
    spend_commit_fn: Callable[..., Any],
    tool_dispatcher: Callable[..., Any],
) -> OpenModelSolver:
    """Construct the V2 self-distill solver only under exact Proposal V3 authority."""

    from lab.experiments.arm_registry import adapter
    from lab.experiments.round5_corpus_run import ADAPTER_ID
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
    from lab.qualification.u8b_gate2_v3_execution import (
        PrimaryExecutionProposalV3,
        build_exact_provider_policy,
    )
    from lab.qualification.u8b_gate2_v4_execution import PrimaryExecutionProposalV4

    if not isinstance(gate2_guard, Gate2V2ProviderGuard):
        raise TypeError("Gate 2 V2 open-model factory requires the V2 provider guard")
    actual_tariffs = (
        Decimal(str(spend_meter.prefill_per_mtok)),
        Decimal(str(spend_meter.sample_per_mtok)),
        Decimal(str(spend_meter.max_spend_usd)),
    )
    expected_tariffs = (
        Decimal("0.33"),
        Decimal("1.005"),
        Decimal("15.64631040"),
    )
    if actual_tariffs != expected_tariffs:
        raise ValueError("Gate 2 V2 Tinker tariffs or reservation differ from Proposal V3")
    gate2_guard.revalidate_before_provider(local_only=True)
    if not isinstance(
        gate2_guard.proposal,
        (PrimaryExecutionProposalV3, PrimaryExecutionProposalV4),
    ):
        raise TypeError("Gate 2 V2 open-model factory requires Proposal V3/V4 authority")
    expected_policy = build_exact_provider_policy()
    if gate2_guard.proposal.provider_policy != expected_policy:
        raise ValueError("Gate 2 V2 Tinker provider policy differs from Proposal V3")
    registered = adapter(ADAPTER_ID)
    permission = expected_policy.tinker
    if not isinstance(renderer, _CookbookRenderer):
        raise TypeError("Gate 2 V2 requires the authenticated cookbook renderer adapter")
    inner_renderer = renderer._r
    if type(inner_renderer).__qualname__ != "Qwen3_5DisableThinkingRenderer":
        raise ValueError("Gate 2 V2 renderer differs from qwen3_5_disable_thinking")
    stop_sequences = tuple(inner_renderer.get_stop_sequences())
    sampling_params_sha256 = sha256_digest(
        {
            "max_tokens": permission.maximum_sampled_tokens,
            "temperature": permission.temperature,
            "top_p": permission.top_p,
            "stop": stop_sequences,
            "seed": None,
        }
    )
    if (
        getattr(sample_fn, "provider_seed", object()) is not None
        or getattr(sample_fn, "sampling_params_sha256", None) != sampling_params_sha256
    ):
        raise ValueError("Gate 2 V2 sample port differs from the exact decoding policy")
    if (
        registered["base_model"] != permission.base_model
        or registered["tinker_path"] != permission.adapter_path
    ):
        raise RuntimeError("Gate 2 V2 adapter registry moved")

    async def authenticated_sample(prompt_tokens: list[int], maximum_tokens: int) -> Any:
        response = await sample_fn(prompt_tokens, maximum_tokens)
        if not isinstance(response, ProviderSampleResponse):
            raise TypeError("Gate 2 V2 sample port omitted authenticated provider evidence")
        if (
            response.provider_seed is not None
            or response.sampling_params_sha256 != sampling_params_sha256
            or response.actual_model_identity
            != f"{permission.adapter_id}:{permission.adapter_registry_sha256}"
            or response.actual_adapter_path != permission.adapter_path
            or response.adapter_binding_sha256 != permission.adapter_registry_sha256
        ):
            raise RuntimeError("Gate 2 V2 provider response differs from authorized adapter")
        return response

    authenticated_sample.provider_seed = None
    authenticated_sample.sampling_params_sha256 = sampling_params_sha256
    return OpenModelSolver(
        model=registered["base_model"],
        renderer=renderer,
        sample_fn=authenticated_sample,
        adapter_path=registered["tinker_path"],
        adapter_id=ADAPTER_ID,
        context_limit=permission.context_limit,
        max_new_tokens=permission.maximum_sampled_tokens,
        temperature=float(permission.temperature),
        top_p=float(permission.top_p),
        max_turns=permission.maximum_turns,
        timeout_s=float(permission.timeout_seconds),
        max_spend_usd=spend_meter.max_spend_usd,
        spend_meter=spend_meter,
        prefill_per_mtok=spend_meter.prefill_per_mtok,
        sample_per_mtok=spend_meter.sample_per_mtok,
        harness_config=SCAFFOLD_PSGC_V1,
        spend_reserve_fn=spend_reserve_fn,
        spend_commit_fn=spend_commit_fn,
        adapter_binding_sha256=permission.adapter_registry_sha256,
        effective_model_identity=f"{permission.adapter_id}:{permission.adapter_registry_sha256}",
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_OPENMODEL_FACTORY_TOKEN,
        _gate2_tool_dispatcher=tool_dispatcher,
    )


def _create_u8b_gate2_openmodel_solver(
    *,
    gate2_guard,
    renderer: RendererPort,
    sample_fn: SampleFn,
    spend_meter: SpendMeter,
    spend_reserve_fn,
    spend_commit_fn,
    tool_dispatcher,
) -> OpenModelSolver:
    """Construct only the frozen r4sft0-ep2 self-distillation policy for U8B Gate 2."""

    from lab.experiments.arm_registry import adapter
    from lab.experiments.round5_corpus_run import ADAPTER_ID
    from lab.harness_frame import SCAFFOLD_PSGC_V1
    from lab.qualification.u8b_gate2_execution import (
        HARD_CAP_USD,
        TINKER_PREFILL_PER_MTOK,
        TINKER_SAMPLE_PER_MTOK,
        Gate2ProviderGuard,
    )

    if not isinstance(gate2_guard, Gate2ProviderGuard):
        raise TypeError("Gate 2 open-model factory requires the authenticated provider guard")
    actual_tariffs = (
        Decimal(str(spend_meter.prefill_per_mtok)),
        Decimal(str(spend_meter.sample_per_mtok)),
        Decimal(str(spend_meter.max_spend_usd)),
    )
    expected_tariffs = (
        TINKER_PREFILL_PER_MTOK,
        TINKER_SAMPLE_PER_MTOK,
        HARD_CAP_USD,
    )
    if actual_tariffs != expected_tariffs:
        raise ValueError("Gate 2 Tinker tariffs or hard cap differ from authority")
    gate2_guard.revalidate_before_provider(local_only=True)
    registered = adapter(ADAPTER_ID)
    return OpenModelSolver(
        model=registered["base_model"],
        renderer=renderer,
        sample_fn=sample_fn,
        adapter_path=registered["tinker_path"],
        adapter_id=ADAPTER_ID,
        context_limit=65_536,
        max_new_tokens=2_048,
        temperature=0.7,
        top_p=0.95,
        max_turns=20,
        timeout_s=600.0,
        max_spend_usd=spend_meter.max_spend_usd,
        spend_meter=spend_meter,
        prefill_per_mtok=spend_meter.prefill_per_mtok,
        sample_per_mtok=spend_meter.sample_per_mtok,
        harness_config=SCAFFOLD_PSGC_V1,
        spend_reserve_fn=spend_reserve_fn,
        spend_commit_fn=spend_commit_fn,
        _gate2_guard=gate2_guard,
        _gate2_factory_token=_U8B_GATE2_OPENMODEL_FACTORY_TOKEN,
        _gate2_tool_dispatcher=tool_dispatcher,
    )


# --- production backend (ALL tinker/cookbook imports live below, function-local) -----------------


def validate_tinker_runtime_contract() -> None:
    """Validate the pinned SDK surface without constructing a provider client."""
    import inspect  # noqa: PLC0415
    from importlib.metadata import version  # noqa: PLC0415

    try:
        import tinker  # noqa: PLC0415
        from tinker import types as ttypes  # noqa: PLC0415
        from tinker.lib.internal_client_holder import InternalClientHolder  # noqa: PLC0415
        from tinker.lib.public_interfaces.sampling_client import SamplingClient  # noqa: PLC0415
        from tinker.lib.retry_handler import RetryConfig  # noqa: PLC0415
        from tinker_cookbook import model_info, renderers  # noqa: PLC0415

        if version("tinker") != "0.22.7" or version("tinker-cookbook") != "0.4.3":
            raise RuntimeError("installed Tinker runtime differs from the pinned versions")
        required_callables = (
            tinker.ServiceClient,
            tinker.ServiceClient.create_sampling_client,
            InternalClientHolder.execute_with_retries,
            SamplingClient._send_asample_request,
            SamplingClient.sample_async,
            model_info.get_recommended_renderer_name,
            renderers.get_renderer,
        )
        if not all(callable(value) for value in required_callables):
            raise RuntimeError("pinned Tinker runtime is missing a required callable")
        if "retry_config" not in inspect.signature(
            tinker.ServiceClient.create_sampling_client
        ).parameters:
            raise RuntimeError("sampling-client construction no longer accepts retry_config")
        if not {"prompt", "num_samples", "sampling_params"}.issubset(
            inspect.signature(SamplingClient.sample_async).parameters
        ):
            raise RuntimeError("Tinker sample_async signature changed")
        if RetryConfig(enable_retry_logic=False).enable_retry_logic is not False:
            raise RuntimeError("Tinker retry logic cannot be disabled")
        if ttypes.ModelInput.from_ints(tokens=[1]).to_ints() != [1]:
            raise RuntimeError("Tinker ModelInput token round-trip changed")
        params = ttypes.SamplingParams(
            max_tokens=1,
            temperature=0.0,
            top_p=1.0,
            stop=[2],
            seed=None,
        )
        if params.max_tokens != 1:
            raise RuntimeError("Tinker SamplingParams construction changed")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("installed Tinker runtime is incompatible with the sampler") from exc


def build_offline_tinker_renderer(
    model: str,
    *,
    tokenizer_authority: LocalTokenizerAuthority,
    repository_root: Path,
) -> RendererPort:
    """Construct a renderer from the complete authenticated local tokenizer snapshot."""

    from lab.qualification.experiment_spec import LocalTokenizerAuthority  # noqa: PLC0415

    authority = LocalTokenizerAuthority.model_validate(tokenizer_authority)
    if authority.model_id != model:
        raise ValueError("tokenizer authority model differs from renderer model")
    root = Path(repository_root).resolve()
    snapshot = (root / authority.snapshot_path).resolve()
    if root != snapshot and root not in snapshot.parents:
        raise ValueError("tokenizer snapshot escapes the authenticated repository")
    if not snapshot.is_dir():
        raise ValueError("authenticated tokenizer snapshot is absent")
    actual_paths = tuple(sorted(path for path in snapshot.rglob("*") if path.is_file()))
    actual_uris = tuple(path.relative_to(root).as_posix() for path in actual_paths)
    expected_uris = tuple(item.uri for item in authority.files)
    if actual_uris != expected_uris:
        raise ValueError("tokenizer snapshot file population moved")
    by_uri = {item.uri: item for item in authority.files}
    for path, uri in zip(actual_paths, actual_uris, strict=True):
        payload = path.read_bytes()
        ref = by_uri[uri]
        if len(payload) != ref.size_bytes or sha256_bytes(payload) != ref.sha256:
            raise ValueError(f"tokenizer snapshot bytes moved: {uri}")

    from tinker_cookbook import model_info, renderers  # noqa: PLC0415
    from transformers import AutoTokenizer  # noqa: PLC0415

    base_rname = model_info.get_recommended_renderer_name(model)
    rname = _DISABLE_THINKING_RENDERER.get(base_rname, base_rname)
    # cookbook 0.4.3 splits tokenizer names on ``:`` before checking local paths,
    # which truncates every absolute Windows path to its drive letter and can fall
    # through to a Hugging Face network lookup.  Load the already authenticated
    # snapshot directly and explicitly prohibit remote fallback.
    tokenizer = AutoTokenizer.from_pretrained(
        str(snapshot),
        local_files_only=True,
        trust_remote_code=False,
    )
    inner = renderers.get_renderer(rname, tokenizer, model_name=model)
    return _CookbookRenderer(inner)


def _build_admitted_tinker_sampler(
    model: str,
    *,
    renderer: RendererPort,
    adapter_path: str | None,
    adapter_binding_sha256: str | None,
    effective_model_identity: str,
    max_new_tokens: int,
    temperature: float,
    top_p: float,
    context_limit: int = 32768,
    frozen_decoding_authority: DecodingContract | None = None,
    admission_controller=None,
    admission_decision=None,
    provider_seed: int | None = None,
    admission_purpose=None,
    _side_effect_guard: Callable[[], None] | None = None,
    _allow_seedless_stochastic: bool = False,
) -> SampleFn:
    """Create the admitted sampling port after an offline renderer already exists."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    purpose = admission_purpose or AdmissionPurpose.PAID_EVALUATION
    if (adapter_path is None) != (adapter_binding_sha256 is None):
        raise ValueError("adapter path and binding digest must be jointly present or absent")
    if temperature > 0 and provider_seed is None and not _allow_seedless_stochastic:
        raise ValueError("stochastic provider sampling requires the request-authority seed")
    if _allow_seedless_stochastic and _side_effect_guard is None:
        raise ValueError("seedless stochastic sampling requires an exact provider guard")
    if not isinstance(renderer, _CookbookRenderer):
        raise TypeError("production Tinker sampling requires the authenticated cookbook renderer")
    # Resolve and authenticate every sampling value before constructing a service client.
    # Mismatched frozen authority must fail without opening any provider-side session.
    stop_sequences = tuple(renderer._r.get_stop_sequences())
    if not stop_sequences or any(type(token) is not int or token < 0 for token in stop_sequences):
        raise RuntimeError("pinned Qwen renderer must expose nonnegative integer stop tokens")
    stop_token_set = frozenset(stop_sequences)
    sampling_params_payload = {
        "max_tokens": max_new_tokens,
        "temperature": str(Decimal(str(temperature))),
        "top_p": str(Decimal(str(top_p))),
        "stop": stop_sequences,
        "seed": provider_seed,
    }
    if frozen_decoding_authority is not None:
        from lab.qualification.experiment_spec import DecodingContract  # noqa: PLC0415

        decoding = DecodingContract.model_validate(frozen_decoding_authority)
        if (
            max_new_tokens != decoding.max_new_tokens
            or Decimal(str(temperature)) != Decimal(str(decoding.temperature))
            or Decimal(str(top_p)) != Decimal(str(decoding.top_p))
            or context_limit != decoding.context_limit
            or stop_sequences != decoding.stop_sequences
            or decoding.stop_sequences_sha256 != sha256_digest(stop_sequences)
            or provider_seed is None
            or type(provider_seed) is not int
            or not 0 <= provider_seed <= 2**32 - 1
        ):
            raise RuntimeError(
                "actual Tinker sampling settings differ from frozen decoding authority"
            )
        sampling_params_sha256 = sha256_digest(decoding.model_dump(mode="json"))
    else:
        sampling_params_sha256 = sha256_digest(sampling_params_payload)
    def authorize_provider_side_effect() -> None:
        if _side_effect_guard is not None:
            _side_effect_guard()
            return
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=purpose,
        )

    authorize_provider_side_effect()
    import tinker  # noqa: PLC0415
    from tinker import types as ttypes  # noqa: PLC0415
    from tinker.lib.retry_handler import RetryConfig  # noqa: PLC0415

    authorize_provider_side_effect()
    service = tinker.ServiceClient()
    try:
        holder = service.holder
        holder_execute_with_retries = holder.execute_with_retries
    except AttributeError as exc:
        raise RuntimeError(
            "Tinker service does not expose the pinned one-shot request authority"
        ) from exc
    if not callable(holder_execute_with_retries):
        raise RuntimeError("Tinker holder retry authority is not callable")

    # RetryConfig does not disable InternalClientHolder's five-minute retry loop in
    # Tinker 0.22.7. Replace it before client creation with a one-shot delegate.
    async def execute_once(func, *args, **kwargs):
        return await func(*args, **kwargs)

    try:
        holder.execute_with_retries = execute_once
    except (AttributeError, TypeError) as exc:
        raise RuntimeError("Tinker holder retry authority cannot be disabled") from exc
    if holder.execute_with_retries is not execute_once:
        raise RuntimeError("Tinker holder retained hidden retry logic")

    retry_config = RetryConfig(enable_retry_logic=False)
    sampling = (
        service.create_sampling_client(model_path=adapter_path, retry_config=retry_config)
        if adapter_path
        else service.create_sampling_client(base_model=model, retry_config=retry_config)
    )
    try:
        retry_enabled = sampling.retry_handler.config.enable_retry_logic
    except AttributeError as exc:
        raise RuntimeError("sampling client does not expose its retry-disable authority") from exc
    if retry_enabled is not False:
        raise RuntimeError("sampling client retained hidden retry logic")
    try:
        send_request_once = sampling._send_asample_request
    except AttributeError as exc:
        raise RuntimeError("sampling client does not expose its provider-send boundary") from exc
    if not callable(send_request_once):
        raise RuntimeError("sampling client provider-send boundary is not callable")

    # SamplingClient loops on None/429 even with RetryConfig disabled. Grant one
    # provider-send permit per sample call; hidden redispatch fails before network.
    send_state = {"active": False, "count": 0}

    async def guarded_send_request(*args, **kwargs):
        if not send_state["active"]:
            raise RuntimeError("Tinker attempted a provider send outside an admitted sample call")
        if send_state["count"] != 0:
            raise RuntimeError("Tinker attempted a second provider send for one sample call")
        send_state["count"] = 1
        result = await send_request_once(*args, **kwargs)
        if result is None:
            raise RuntimeError(
                "Tinker returned a retry/backpressure result; a fresh admitted run is required"
            )
        return result

    try:
        sampling._send_asample_request = guarded_send_request
    except (AttributeError, TypeError) as exc:
        raise RuntimeError("Tinker provider-send boundary cannot be guarded") from exc
    if sampling._send_asample_request is not guarded_send_request:
        raise RuntimeError("Tinker provider-send boundary retained hidden redispatch authority")
    # STOP SEQUENCES are load-bearing (probe finding 2): without them sampling runs past the
    # end-of-turn marker to max_tokens — the probe's model echoed the 28k tool result verbatim
    # for exactly 3 x max_new_tokens and exhausted as malformed.
    params = ttypes.SamplingParams(
        max_tokens=max_new_tokens,
        temperature=temperature,
        top_p=top_p,
        stop=list(stop_sequences),
        seed=provider_seed,
    )

    async def sample_fn(prompt_tokens: list[int], _max_new: int):
        # Defense in depth for callers that retain and invoke the production port directly.
        if _max_new != max_new_tokens:
            raise RuntimeError("runtime max_new_tokens differs from frozen sampling authority")
        authorize_provider_side_effect()
        model_input = ttypes.ModelInput.from_ints(tokens=prompt_tokens)
        if send_state["active"]:
            raise RuntimeError("concurrent use of the one-shot Tinker sampler is prohibited")
        send_state["active"] = True
        send_state["count"] = 0
        try:
            resp = await sampling.sample_async(
                prompt=model_input, num_samples=1, sampling_params=params
            )
            if send_state["count"] != 1:
                raise RuntimeError(
                    "Tinker sample response did not follow exactly one provider send"
                )
        finally:
            send_state["active"] = False
        sequences = getattr(resp, "sequences", None)
        if not isinstance(sequences, (list, tuple)) or len(sequences) != 1:
            raise RuntimeError("Tinker sample response must contain exactly one sequence")
        sequence = sequences[0]
        stop_reason = sequence.stop_reason
        if not isinstance(stop_reason, str):
            stop_reason = getattr(stop_reason, "value", None) or str(stop_reason)
        if stop_reason not in {"stop", "length"}:
            raise RuntimeError("Tinker returned an unsupported stop reason")
        tokens = getattr(sequence, "tokens", None)
        if not isinstance(tokens, (list, tuple)) or any(
            type(token) is not int or token < 0 for token in tokens
        ):
            raise RuntimeError("Tinker returned invalid sampled token ids")
        stop_positions = [index for index, token in enumerate(tokens) if token in stop_token_set]
        if stop_reason == "stop":
            if stop_positions != [len(tokens) - 1]:
                raise RuntimeError(
                    "stopped Tinker sequence must end with exactly one sampled stop token"
                )
        elif stop_positions:
            raise RuntimeError("length-limited Tinker sequence must not contain a stop token")
        return ProviderSampleResponse(
            tokens=tuple(tokens),
            stop_reason=stop_reason,
            provider_seed=provider_seed,
            sampling_params_sha256=sampling_params_sha256,
            actual_model_identity=effective_model_identity,
            actual_adapter_path=adapter_path,
            adapter_binding_sha256=adapter_binding_sha256,
            backend_identity="tinker",
        )

    sample_fn.provider_seed = provider_seed
    sample_fn.sampling_params_sha256 = sampling_params_sha256

    return sample_fn


def _build_u8b_gate2_v2_tinker_sampler(
    *,
    gate2_guard: object,
    renderer: RendererPort,
) -> SampleFn:
    """Build Proposal V3's exact seedless sampler behind the V2 provider guard."""

    from lab.experiments.arm_registry import adapter
    from lab.experiments.round5_corpus_run import ADAPTER_ID
    from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
    from lab.qualification.u8b_gate2_v3_execution import (
        PrimaryExecutionProposalV3,
        build_exact_provider_policy,
    )
    from lab.qualification.u8b_gate2_v4_execution import PrimaryExecutionProposalV4

    if not isinstance(gate2_guard, Gate2V2ProviderGuard):
        raise TypeError("Gate 2 V2 sampler requires the V2 provider guard")
    gate2_guard.revalidate_before_provider()
    if not isinstance(
        gate2_guard.proposal,
        (PrimaryExecutionProposalV3, PrimaryExecutionProposalV4),
    ):
        raise TypeError("Gate 2 V2 sampler requires Proposal V3/V4 authority")
    policy = build_exact_provider_policy()
    if gate2_guard.proposal.provider_policy != policy:
        raise ValueError("Gate 2 V2 sampler policy differs from Proposal V3")
    permission = policy.tinker
    registered = adapter(ADAPTER_ID)
    if (
        registered["base_model"] != permission.base_model
        or registered["tinker_path"] != permission.adapter_path
        or sha256_digest(registered) != permission.adapter_registry_sha256
    ):
        raise RuntimeError("Gate 2 V2 sampler adapter registry moved")
    return _build_admitted_tinker_sampler(
        permission.base_model,
        renderer=renderer,
        adapter_path=permission.adapter_path,
        adapter_binding_sha256=permission.adapter_registry_sha256,
        effective_model_identity=(
            f"{permission.adapter_id}:{permission.adapter_registry_sha256}"
        ),
        max_new_tokens=permission.maximum_sampled_tokens,
        temperature=float(permission.temperature),
        top_p=float(permission.top_p),
        context_limit=permission.context_limit,
        provider_seed=None,
        _side_effect_guard=gate2_guard.revalidate_before_provider,
        _allow_seedless_stochastic=True,
    )


def _build_legacy_tinker_backend(
    model: str,
    *,
    adapter_path: str | None,
    max_new_tokens: int,
    temperature: float,
    top_p: float,
    admission_controller=None,
    admission_decision=None,
    admission_purpose=None,
) -> tuple[RendererPort, SampleFn]:
    """Preserve the Round-4/5 backend for historical runners outside Round-6 production."""

    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    purpose = admission_purpose or AdmissionPurpose.PAID_EVALUATION
    enforce_admission(admission_controller, admission_decision, purpose=purpose)
    import tinker  # noqa: PLC0415
    from tinker import types as ttypes  # noqa: PLC0415
    from tinker_cookbook import model_info, renderers, tokenizer_utils  # noqa: PLC0415

    enforce_admission(admission_controller, admission_decision, purpose=purpose)
    service = tinker.ServiceClient()
    sampling = (
        service.create_sampling_client(model_path=adapter_path)
        if adapter_path
        else service.create_sampling_client(base_model=model)
    )
    base_renderer_name = model_info.get_recommended_renderer_name(model)
    renderer_name = _DISABLE_THINKING_RENDERER.get(base_renderer_name, base_renderer_name)
    tokenizer = tokenizer_utils.get_tokenizer(model)
    inner = renderers.get_renderer(renderer_name, tokenizer, model_name=model)
    renderer = _CookbookRenderer(inner)
    params = ttypes.SamplingParams(
        max_tokens=max_new_tokens,
        temperature=temperature,
        top_p=top_p,
        stop=inner.get_stop_sequences(),
    )

    async def sample_fn(prompt_tokens: list[int], _max_new: int):
        enforce_admission(admission_controller, admission_decision, purpose=purpose)
        model_input = ttypes.ModelInput.from_ints(tokens=prompt_tokens)
        response = await sampling.sample_async(
            prompt=model_input, num_samples=1, sampling_params=params
        )
        return list(response.sequences[0].tokens)

    return renderer, sample_fn


def _build_tinker_backend(
    model: str,
    *,
    adapter_path: str | None,
    adapter_binding_sha256: str | None = None,
    effective_model_identity: str | None = None,
    max_new_tokens: int,
    temperature: float,
    top_p: float,
    context_limit: int = 32768,
    frozen_decoding_authority: DecodingContract | None = None,
    admission_controller=None,
    admission_decision=None,
    provider_seed: int | None = None,
    admission_purpose=None,
    tokenizer_authority: LocalTokenizerAuthority | None = None,
    repository_root: Path | None = None,
) -> tuple[RendererPort, SampleFn]:
    """Compose an offline renderer with the separately admitted sampling client."""

    if tokenizer_authority is None or repository_root is None:
        raise ValueError("production renderer requires exact local tokenizer authority")
    if adapter_path is not None and effective_model_identity is None:
        raise ValueError("candidate sampling requires immutable effective model identity")
    renderer = build_offline_tinker_renderer(
        model,
        tokenizer_authority=tokenizer_authority,
        repository_root=repository_root,
    )
    sample_fn = _build_admitted_tinker_sampler(
        model,
        renderer=renderer,
        adapter_path=adapter_path,
        adapter_binding_sha256=adapter_binding_sha256,
        effective_model_identity=effective_model_identity or model,
        max_new_tokens=max_new_tokens,
        temperature=temperature,
        top_p=top_p,
        context_limit=context_limit,
        frozen_decoding_authority=frozen_decoding_authority,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
        provider_seed=provider_seed,
        admission_purpose=admission_purpose,
    )
    return renderer, sample_fn


def preflight_tinker_sampling(
    *,
    model: str,
    adapter_path: str | None,
    meter: SpendMeter,
    admission_controller=None,
    admission_decision=None,
    spend_reserve_fn=None,
    spend_commit_fn=None,
    tokenizer_authority: LocalTokenizerAuthority | None = None,
    repository_root: Path | None = None,
) -> dict[str, int | float]:
    """One-token paid loadability probe, charged to the same strict arm meter as the gate."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    renderer, sample_fn = _build_tinker_backend(
        model,
        adapter_path=adapter_path,
        max_new_tokens=1,
        temperature=0.0,
        top_p=1.0,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
        provider_seed=None,
        tokenizer_authority=tokenizer_authority,
        repository_root=repository_root,
    )
    messages = renderer.initial_messages("Sampling loadability preflight.", [])
    prompt_tokens = renderer.prompt_tokens(messages)
    meter.assert_can_sample(len(prompt_tokens), 1)
    # `_build_tinker_backend` is intentionally injectable in tests and alternate runners, so
    # revalidate here as well as inside the production sample port.
    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    reservation_id = (
        spend_reserve_fn(len(prompt_tokens), 1) if spend_reserve_fn is not None else None
    )
    runner = asyncio.Runner()
    try:
        sampled_response = runner.run(sample_fn(prompt_tokens, 1))
    finally:
        runner.close()
    if not isinstance(sampled_response, ProviderSampleResponse):
        raise TypeError("sampling preflight omitted the exact provider stop reason")
    sampled_tokens = list(sampled_response.tokens)
    if len(sampled_tokens) > 1:
        raise RuntimeError(f"one-token preflight returned {len(sampled_tokens)} tokens")
    if spend_commit_fn is not None:
        spend_commit_fn(reservation_id, len(sampled_tokens))
    before = meter.spent_usd
    meter.charge(len(prompt_tokens), len(sampled_tokens))
    return {
        "input_tokens": len(prompt_tokens),
        "output_tokens": len(sampled_tokens),
        "cost_usd": meter.spent_usd - before,
    }


# plan decision 6, per-family (cookbook 0.4.3 registry names; extend when a fallback joins).
_DISABLE_THINKING_RENDERER = {
    "qwen3": "qwen3_disable_thinking",
    "qwen3_5": "qwen3_5_disable_thinking",
    "nemotron3": "nemotron3_disable_thinking",
}


class _CookbookRenderer:
    """Adapter: tinker-cookbook renderer -> RendererPort (cookbook 0.4.3 API: Message is a
    TypedDict; ToolCall.function.arguments is a JSON STRING; parse_response returns
    (Message, ParseTermination)). Kept thin; the renderer golden test (1e) pins byte behavior
    per version. `parse` stashes the RAW cookbook Message on the ParsedTurn so
    `assistant_message` replays it VERBATIM into history — reconstructing it would drop the
    model's own tool_calls from the rendered conversation."""

    def __init__(self, inner):
        self._r = inner

    def initial_messages(self, system_text: str, tools: list[dict]) -> list[dict]:
        from tinker_cookbook.renderers import ToolSpec  # noqa: PLC0415

        specs = [
            ToolSpec(name=t["name"], description=t["description"], parameters=t["input_schema"])
            for t in tools
        ]
        return self._r.create_conversation_prefix_with_tools(specs, system_prompt=system_text)

    def prompt_tokens(self, messages: list[dict]) -> list[int]:
        return list(self._r.build_generation_prompt(messages).to_ints())

    def parse(self, tokens: list[int]) -> ParsedTurn:
        import json as _json  # noqa: PLC0415

        from tinker_cookbook.renderers import get_text_content  # noqa: PLC0415

        msg, termination = self._r.parse_response(tokens)
        calls: list[tuple[str, dict]] = []
        malformed = bool(msg.get("unparsed_tool_calls")) or (
            str(getattr(termination, "name", termination)).upper().endswith("MALFORMED")
        )
        for tc in msg.get("tool_calls") or []:
            fn = tc["function"] if isinstance(tc, dict) else tc.function
            name = fn["name"] if isinstance(fn, dict) else fn.name
            raw_args = fn["arguments"] if isinstance(fn, dict) else fn.arguments
            try:  # OpenAI-shape: arguments is a JSON string
                args = _json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                if not isinstance(args, dict):
                    raise ValueError("arguments not an object")
            except (ValueError, TypeError):
                malformed = True  # unparseable arguments = a malformed call, agent gets feedback
                continue
            calls.append((name, args))
        try:
            text = get_text_content(msg) or ""
        except Exception:  # noqa: BLE001 — text extraction must never kill the episode
            content = msg.get("content", "")
            text = content if isinstance(content, str) else ""
        return ParsedTurn(text=text, tool_calls=calls, malformed=malformed, raw_msg=msg)

    def tool_result_message(self, name: str, result: str) -> dict:
        # role "tool" renders as a user-role <tool_response> block in the qwen3 renderers.
        return {"role": "tool", "name": name, "content": result}

    def assistant_message(self, turn: ParsedTurn) -> dict:
        if turn.raw_msg is not None:
            return turn.raw_msg  # verbatim replay: keeps the model's tool_calls in history
        return {"role": "assistant", "content": turn.text}
