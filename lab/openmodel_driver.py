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

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from lab.harness_frame import (
    BASELINE,
    HarnessConfig,
    canonical_dict,
    config_hash,
    intercept_submit,
    mechanisms_module_hash,
    render_scaffolds,
    resolve_scaffolds,
    resolve_validators,
)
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
    """async (prompt_tokens, max_new_tokens) -> (sampled_token_ids, stop_reason)."""

    async def __call__(self, prompt_tokens: list[int], max_new_tokens: int) -> Any: ...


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
    ):
        if admission_controller is not None or admission_decision is not None:
            from lab.qualification.admission import (
                AdmissionPurpose,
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
                purpose=getattr(
                    getattr(admission_decision, "request", None),
                    "purpose",
                    AdmissionPurpose.PAID_EVALUATION,
                ),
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
        self._spend_reserve_fn = spend_reserve_fn
        self._spend_commit_fn = spend_commit_fn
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
            from lab.qualification.admission import AdmissionPurpose, enforce_admission

            enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=AdmissionPurpose.PAID_EVALUATION,
            )
            self._renderer, self._sample_fn = _build_tinker_backend(
                self.model,
                adapter_path=self.adapter_path,
                max_new_tokens=self.max_new_tokens,
                temperature=self.temperature,
                top_p=self.top_p,
                admission_controller=self._admission_controller,
                admission_decision=self._admission_decision,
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

        started = time.monotonic()
        text_parts: list[str] = []
        sandbox_files: dict[str, str] = {}
        consecutive_malformed = 0
        streak_malformed = False

        def _extras(subtype: str) -> dict:
            return {
                "trajectory": observations,
                "message_stream": message_stream,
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
            from lab.qualification.admission import (
                AdmissionDeniedError,
                AdmissionPurpose,
                enforce_admission,
            )

            enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=AdmissionPurpose.PAID_EVALUATION,
            )
            reservation_id = (
                self._spend_reserve_fn(len(prompt_tokens), self.max_new_tokens)
                if self._spend_reserve_fn is not None
                else None
            )
            remaining = None if deadline is None else max(deadline - time.monotonic(), 1.0)
            try:
                if remaining is not None:
                    sampled = await asyncio.wait_for(
                        sample_fn(prompt_tokens, self.max_new_tokens), timeout=remaining
                    )
                else:
                    sampled = await sample_fn(prompt_tokens, self.max_new_tokens)
            except TimeoutError:
                return _salvaged("timeout")
            except SpendCapExceededError:
                raise  # LOUD halt: the operator decides; never absorbed into a subtype
            except AdmissionDeniedError:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — sampling API failure = apparatus
                text_parts.append(_safe_err(exc))
                return NO_ANSWER, _extras("agent_infra")
            sampled_tokens = list(sampled)
            if self._spend_commit_fn is not None:
                self._spend_commit_fn(reservation_id, len(sampled_tokens))
            self.meter.charge(len(prompt_tokens), len(sampled_tokens))
            # token-fidelity ledger: exactly what was sent + exactly what came back, per turn.
            self._episode_tokens.append((list(prompt_tokens), sampled_tokens))
            turn = renderer.parse(sampled_tokens)
            if turn.text:
                text_parts.append(turn.text)
            messages.append(renderer.assistant_message(turn))
            _content: list[dict] = []
            if turn.text:
                _content.append({"type": "text", "text": turn.text})
            for _i, (_name, _args) in enumerate(turn.tool_calls):
                _content.append(
                    {
                        "type": "tool_call",
                        "id": f"t{len(self._episode_tokens)}-{_i}",
                        "name": _name,
                        "arguments": dict(_args),
                    }
                )
            message_stream.append({"role": "assistant", "content": _content})

            if not turn.tool_calls:
                # an ACTIONLESS turn (malformed tool-call syntax, prose-only, or empty): nudge
                # with structured feedback and count the streak; a policy that cannot produce a
                # well-formed call after _MAX consecutive nudges ends as malformed-exhaustion,
                # one that keeps stopping cleanly without acting ends as no-submit — both
                # answerable-wrong, both distinct guardrail metrics (plan decision 8).
                consecutive_malformed += 1
                streak_malformed = streak_malformed or turn.malformed
                if consecutive_malformed >= _MAX_CONSECUTIVE_MALFORMED:
                    return _salvaged(
                        "error_malformed_exhaustion" if streak_malformed else "error_no_submit"
                    )
                messages.append(renderer.tool_result_message("parse_error", _MALFORMED_FEEDBACK))
                message_stream.append({"role": "tool", "content": _MALFORMED_FEEDBACK})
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
                        continue
                    observations.extend(events)
                    submit_box.append(dict(args))
                    ack = await lab_execute_tool("submit_answer", args, None, None)
                    observations.append(
                        {"tool": "submit_answer", "arguments": dict(args), "result": ack}
                    )
                    message_stream.append({"role": "tool", "content": ack})
                    return _salvaged("success")  # accepted submit — the pinned literal
                coerced = coerce_args_to_schema(args, tool_schemas.get(name, {}))
                result = await self._dispatch_tool(name, coerced, observations, sandbox_files)
                messages.append(renderer.tool_result_message(name, result))
                message_stream.append({"role": "tool", "content": result})
        return _salvaged("error_max_turns")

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
        try:
            from src.database import async_session_factory

            async with async_session_factory() as db:
                result = await lab_execute_tool(name, args or {}, db, None)
        except EvaluatorValidationError:
            raise
        except Exception as exc:  # noqa: BLE001 — an unknown/failed tool is agent-visible text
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


# --- production backend (ALL tinker/cookbook imports live below, function-local) -----------------


def _build_tinker_backend(
    model: str,
    *,
    adapter_path: str | None,
    max_new_tokens: int,
    temperature: float,
    top_p: float,
    admission_controller=None,
    admission_decision=None,
) -> tuple[RendererPort, SampleFn]:
    """Resolve the tinker-cookbook renderer + a Tinker SamplingClient into the loop's ports.
    FUNCTION-LOCAL imports (the claude_agent_sdk precedent): the module imports hermetically
    without the SDK installed; deps in lab/experiments/requirements-tinker.txt."""
    from lab.qualification.admission import AdmissionPurpose, enforce_admission

    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    import tinker  # noqa: PLC0415
    from tinker import types as ttypes  # noqa: PLC0415
    from tinker_cookbook import model_info, renderers  # noqa: PLC0415

    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
    )
    service = tinker.ServiceClient()
    sampling = (
        service.create_sampling_client(model_path=adapter_path)
        if adapter_path
        else service.create_sampling_client(base_model=model)
    )
    from tinker_cookbook import tokenizer_utils  # noqa: PLC0415

    base_rname = model_info.get_recommended_renderer_name(model)
    # plan decision 6: think policy = DISABLED, byte-identical across SFT/RL/eval. Explicit
    # per-family map (verified against get_renderer's registry, cookbook 0.4.3) — never munge.
    rname = _DISABLE_THINKING_RENDERER.get(base_rname, base_rname)
    tokenizer = tokenizer_utils.get_tokenizer(model)
    inner = renderers.get_renderer(rname, tokenizer, model_name=model)
    renderer = _CookbookRenderer(inner)
    # STOP SEQUENCES are load-bearing (probe finding 2): without them sampling runs past the
    # end-of-turn marker to max_tokens — the probe's model echoed the 28k tool result verbatim
    # for exactly 3 x max_new_tokens and exhausted as malformed.
    params = ttypes.SamplingParams(
        max_tokens=max_new_tokens,
        temperature=temperature,
        top_p=top_p,
        stop=inner.get_stop_sequences(),
    )

    async def sample_fn(prompt_tokens: list[int], _max_new: int):
        # Defense in depth for callers that retain and invoke the production port directly.
        enforce_admission(
            admission_controller,
            admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        model_input = ttypes.ModelInput.from_ints(tokens=prompt_tokens)
        resp = await sampling.sample_async(
            prompt=model_input, num_samples=1, sampling_params=params
        )
        return list(resp.sequences[0].tokens)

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
        sampled_tokens = list(runner.run(sample_fn(prompt_tokens, 1)))
    finally:
        runner.close()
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
