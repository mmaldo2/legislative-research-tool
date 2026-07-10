"""Round 4 SFT-corpus pipeline: curation (the training_reward row adapter), the SPLIT exporter
(select-by-reward vs export-messages — the structural gold-freedom wall), renderer-based corpus
build, and the corpus manifest (plan task Phase 3; module-hashed from Phase 1 so every manifest
witnesses these bytes as they evolve).

Phase-1 scope: the ROW ADAPTER only — the reward-semantics tie the REV 4.9 property test pins.
The exporter/build/manifest land in Phase 3 behind their integrity gates.
"""

import json as _json

from lab.experiments.lift_analysis import graded_correct
from lab.scoring import training_reward


def training_reward_for_row(row: dict) -> int | None:
    """The training-facing reward for one persisted trace row (REV 4.9 §2).

    Composes POPULATION eligibility with the contract-hashed pure core: apparatus rows (infra
    subtypes / mechanism-crash — exactly `graded_correct(row) is None`) return None = EXCLUDED
    (discarded from corpus and RL batches, never reward-0; excluded-vs-zero differ under
    remove_constant_reward_groups). Everything else scores through `scoring.training_reward`
    on the two persisted subscore scalars. Property tie (pinned in tests):
    `training_reward_for_row(row) == 1 ⟺ graded_correct(row) is True ∧ grounded == 1.0`."""
    if graded_correct(row) is None:
        return None
    sub = row["verdict"]["subscores"]
    return training_reward(sub.get("answer_correct"), sub.get("grounded"))


# ====================================================================================
# Phase-3 exporter (plan decisions 9/11; REV 4.9 §3). TWO-STAGE SPLIT — the structural
# gold-freedom wall:
#   SELECT  reads trace rows (verdict/grounded/subtype/trajectory — it MAY see gold, it
#           emits only row KEYS + exclusion tallies + scan NEEDLES, never text);
#   EXPORT  reads sidecar message streams + an ExportView of the trace row that RAISES
#           on gold/params/verdict/feedback access — rendered conversations cannot
#           contain what the export path cannot touch.
# ====================================================================================

_EXPORT_FORBIDDEN = ("gold", "params", "verdict", "feedback", "dataset_fingerprint")

# a run_python call whose args exceed this is PASTE-MODE (teacher inlined retrieved data —
# untrainable: the student's generation cap is ~2k tokens) -> excluded, tallied.
_PASTE_MODE_ARG_CHARS = 8000
# rendered conversations must fit the STUDENT's context with generation headroom
# (the teacher runs 200K Claude context — an episode can legally exceed the student's 64K).
_STUDENT_CONTEXT = 65536
_STUDENT_HEADROOM = 2048


class ExportView:
    """The export path's ONLY window onto a trace row: gold-bearing keys raise. Structural,
    tested — not a convention."""

    def __init__(self, row: dict):
        self._row = row

    def __getitem__(self, key: str):
        if key in _EXPORT_FORBIDDEN:
            raise AssertionError(f"export path touched forbidden trace key {key!r}")
        return self._row[key]

    def get(self, key: str, default=None):
        if key in _EXPORT_FORBIDDEN:
            raise AssertionError(f"export path touched forbidden trace key {key!r}")
        return self._row.get(key, default)


def select_corpus_rows(trace_rows: list[dict]) -> tuple[dict, dict, dict]:
    """SELECTION (may see gold; emits keys/tallies/needles only). Returns
    (selected: {(instance_id, ordinal) -> reason}, tallies, needles: {key -> [str, ...]}).

    Answerable rows: `training_reward_for_row == 1` (graded-correct AND fully grounded).
    Refusal twins: `is_refusal AND verdict.passed` (correct-refusal demonstrations — the
    corpus must show WHEN to refuse or SFT teaches never-refuse -> fabrication).
    Needles (REV 4.9 §3 scope, HIGH-ENTROPY only): the serialized gold JSON + params ids —
    handed to the export-side scan, never into any rendered text."""
    selected: dict = {}
    tallies = {"answerable_kept": 0, "refusal_kept": 0, "wrong_or_ungrounded": 0,
               "apparatus_excluded": 0, "refusal_failed": 0, "mixed_pair": 0}
    needles: dict = {}
    seen: dict = {}
    for row in trace_rows:
        iid = row["instance_id"]
        ordinal = seen.get(iid, 0)
        seen[iid] = ordinal + 1
        key = (iid, ordinal)
        # Round 5 (plan D13): a two-member row straddling a split boundary belongs to NEITHER
        # population — excluded and TALLIED (visible, never silently claimed). Applies to
        # answerable pairs and the covoting crossbody twin alike (both carry real members).
        row_params = row.get("params") or {}
        if "mixed" in (row_params.get("split"), row_params.get("train_split")):
            tallies["mixed_pair"] += 1
            continue
        if row.get("is_refusal"):
            if row["verdict"]["passed"]:
                selected[key] = "refusal_correct"
                tallies["refusal_kept"] += 1
            else:
                tallies["refusal_failed"] += 1
        else:
            r = training_reward_for_row(row)
            if r is None:
                tallies["apparatus_excluded"] += 1
                continue
            if r == 1:
                selected[key] = "training_reward"
                tallies["answerable_kept"] += 1
            else:
                tallies["wrong_or_ungrounded"] += 1
                continue
        params = row.get("params") or {}
        # REFUSAL twins carry NO params-id needles: the member_summary twin PROMPT names the
        # fabricated id by design (lift_instances — the question IS "the member with id X"),
        # and a twin's gold is REFUSAL, not the id. The id-needle exists to catch INJECTED
        # retrieval identifiers on answerable rows; on twins it only false-positives (found
        # live: 50/50 r4teach1 twins). The gold needle stays (REFUSAL is low-entropy-skipped).
        id_needles = (
            []
            if row.get("is_refusal")
            else [str(v) for k, v in params.items() if k in ("person_id", "person_a", "person_b")]
        )
        needles[key] = [
            _json.dumps(row.get("gold"), sort_keys=True, default=str),
            *id_needles,
        ]
    return selected, tallies, needles


def _policy_consistent(row_policy: dict, generating_policy: dict) -> bool:
    """PURE (seam-audit H3): does one row's recorded runtime policy match the declared
    corpus label? teacher => the declared Claude model, no adapter; self-distill => the
    declared adapter_id on the tinker backend."""
    if generating_policy["kind"] == "teacher":
        return (
            row_policy.get("model") == generating_policy.get("model")
            and not row_policy.get("adapter_id")
        )
    return (
        row_policy.get("adapter_id") == generating_policy.get("adapter_id")
        and row_policy.get("backend") == "tinker"
    )


def _result_text(content) -> str:
    """Normalize an SDK tool-result payload (str | [{'type':'text','text':...}] | None)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return "" if content is None else str(content)


def stream_to_messages(stream: list[dict]) -> tuple[list[dict], dict]:
    """Sidecar message stream -> serializable conversation turns (OpenAI-shaped tool_calls
    with JSON-string arguments — the loader reconstructs cookbook ToolCall objects).
    Returns (turns, flags): flags mark paste-mode / think-tag violations for exclusion."""
    turns: list[dict] = []
    flags = {"paste_mode": False, "think_tag": False, "n_assistant": 0}
    for m in stream:
        if m.get("role") == "assistant":
            text_parts, calls = [], []
            for p in m.get("content") or []:
                if p.get("type") == "text":
                    text_parts.append(p["text"])
                    if "<think>" in p["text"]:
                        flags["think_tag"] = True  # think policy: DISABLED, byte-identical
                elif p.get("type") == "tool_call":
                    args = _json.dumps(p.get("arguments") or {})
                    if len(args) > _PASTE_MODE_ARG_CHARS:
                        flags["paste_mode"] = True
                    calls.append({
                        "type": "function", "id": p.get("id"),
                        "function": {"name": p.get("name"), "arguments": args},
                    })
            turn: dict = {"role": "assistant", "content": " ".join(text_parts)}
            if calls:
                turn["tool_calls"] = calls
            turns.append(turn)
            flags["n_assistant"] += 1
        else:
            turns.append({"role": "tool", "content": _result_text(m.get("content"))})
    return turns, flags


def scan_input_segments(segments: list[str], needles: list[str]) -> list[str]:
    """REV 4.9 §3 scoped scan: INPUT-SOURCED segments only (system prompt, scaffold, user
    prompt, interceptor feedback) scanned for HIGH-ENTROPY needles (serialized gold JSON,
    params ids). Bare low-entropy ints are out of scope BY THE REV. Returns hits."""
    hits = []
    for needle in needles:
        if len(needle) < 8:
            continue  # low-entropy: out of the pinned scope
        for seg in segments:
            if needle in seg:
                hits.append(needle[:60])
    return hits


def _student_context_parts(template_id: str) -> tuple[str, list[dict]]:
    """The STUDENT's canonical episode birth — byte-identical to what OpenModelSolver builds
    at eval time (the matched-pair invariant, plan decision 7): system prompt + promoted-config
    scaffold text, and the same tool list."""
    # Round 5 (plan D15): the previously-UNASSERTED inline copy — now the shared, import-time
    # hash-asserted definition (the matched-pair student-context invariant's weakest link fixed).
    from lab.harness_frame import (
        SCAFFOLD_PSGC_V1,
        render_scaffolds,
        resolve_scaffolds,
    )
    from lab.openmodel_driver import _RUN_PYTHON_TOOL_DEF
    from lab.solvers import (
        _AGENT_SYSTEM_PROMPT,
        TEMPLATE_TOOLS,
        research_tool_for,
        submit_tool_for,
    )

    cfg = SCAFFOLD_PSGC_V1
    scaffold_text, _events = render_scaffolds(resolve_scaffolds(cfg), template_id)
    system_text = (
        _AGENT_SYSTEM_PROMPT + "\n\n" + scaffold_text if scaffold_text else _AGENT_SYSTEM_PROMPT
    )
    tools = [research_tool_for(n) for n in TEMPLATE_TOOLS[template_id]]
    tools.append(_RUN_PYTHON_TOOL_DEF)
    tools.append(submit_tool_for(template_id))
    return system_text, tools


def _feedback_segments(stream: list[dict]) -> list[str]:
    """Interceptor feedback = tool results that FOLLOW a submit_answer call (ack or rejection);
    input-sourced text the REV 4.9 §3 scan covers. Data-tool results are out of the pinned
    scope (they legitimately contain params ids post-retrieval)."""
    out, after_submit = [], False
    for m in stream:
        if m.get("role") == "assistant":
            after_submit = any(
                p.get("type") == "tool_call" and p.get("name") == "submit_answer"
                for p in m.get("content") or []
            )
        elif after_submit:
            out.append(_result_text(m.get("content")))
            after_submit = False
    return out


def render_corpus_conversation(template_id: str, prompt: str, turns: list[dict], renderer):
    """THE shared corpus renderer — export_corpus computes the corpus hash through this exact
    function and tinker_runs re-renders through it at train time (hash equality = the trainer
    consumed byte-identical Datums; drift in either direction fails the verify). Returns
    (model_input, weights_tensor, tokens, weights_ints)."""
    from tinker_cookbook.renderers import ToolCall, ToolSpec, TrainOnWhat

    system_text, tools = _student_context_parts(template_id)
    specs = [
        ToolSpec(name=t["name"], description=t["description"], parameters=t["input_schema"])
        for t in tools
    ]
    msgs = renderer.create_conversation_prefix_with_tools(specs, system_prompt=system_text)
    msgs = [*msgs, {"role": "user", "content": prompt}]
    for turn in turns:
        if turn["role"] == "assistant" and turn.get("tool_calls"):
            calls = [
                ToolCall(
                    type="function",
                    id=c.get("id"),
                    function=ToolCall.FunctionBody(
                        name=c["function"]["name"], arguments=c["function"]["arguments"]
                    ),
                )
                for c in turn["tool_calls"]
            ]
            msgs.append({"role": "assistant", "content": turn["content"], "tool_calls": calls})
        else:
            msgs.append({"role": turn["role"], "content": turn["content"]})
    mi, weights = renderer.build_supervised_example(
        msgs, train_on_what=TrainOnWhat.ALL_ASSISTANT_MESSAGES
    )
    tokens = list(mi.to_ints())
    w = [int(bool(x)) for x in list(weights)]
    return mi, weights, tokens, w


def export_corpus(
    run_id: str,
    *,
    generating_policy: dict,
    model: str = "Qwen/Qwen3.5-4B",
    renderer_name: str = "qwen3_5_disable_thinking",
    out_dir=None,
) -> dict:
    """The Phase-3 export: teacher run -> curated, rendered, integrity-gated student corpus.

    Emits `corpus_{run_id}.jsonl` (conversations: the canonical human-auditable artifact) and
    `corpus_manifest_{run_id}.json` (counts, exclusion tallies, ZERO-HIT scan result, version
    stamps, module_hashes, Datum-level corpus hash). Gates RAISE on: mixed run signatures,
    split-audit failure, any scan hit, any think-tag row. Excluded-not-fatal (tallied):
    paste-mode, student-context overflow, missing sidecar (crash-window orphans).

    Round 5 (plan D10): `generating_policy` is REQUIRED — every corpus is labeled with the
    policy that produced its rows (teacher swap, never filter swap; unlabeled rows cannot
    exist because the export refuses to run). Shape: {"kind": "teacher", "model": ...} for a
    Claude-taught corpus, or {"kind": "self-distill", "adapter_id": <registered in
    lab/experiments/arm_registry.py>} for rejection-sampled rows — the adapter's tinker path
    + provenance ref are resolved from the registry and recorded (adapter lineage)."""
    import hashlib

    if not isinstance(generating_policy, dict) or "kind" not in generating_policy:
        raise ValueError("generating_policy must be a dict with a 'kind' (plan D10)")
    generating_policy = dict(generating_policy)
    if generating_policy["kind"] == "self-distill":
        from lab.experiments.arm_registry import adapter as _adapter

        rec = _adapter(generating_policy["adapter_id"])  # KeyError = unregistered lineage
        generating_policy.setdefault("tinker_path", rec["tinker_path"])
        generating_policy.setdefault("base_model", rec["base_model"])
        generating_policy.setdefault("provenance", rec["provenance"])
    elif generating_policy["kind"] != "teacher":
        raise ValueError(f"unknown generating_policy kind {generating_policy['kind']!r}")

    from tinker_cookbook import renderers as cb_renderers
    from tinker_cookbook import tokenizer_utils

    from lab.experiments import lift_analysis as la
    from lab.harness import RUNS_DIR
    from lab.manifest import RunManifest, module_hashes

    out_dir = RUNS_DIR if out_dir is None else out_dir
    manifest = RunManifest.load(run_id, out_dir)
    rows: list[dict] = []
    for name in manifest.cell_files:
        for line in (out_dir / name).read_text(encoding="utf-8").splitlines():
            rows.append(_json.loads(line))
    sigs = {
        (
            r["grading_contract_hash"],
            r["content_hash"],
            _json.dumps(r["dataset_fingerprint"], sort_keys=True),
            r.get("trace_schema_version", "v1"),
        )
        for r in rows
    }
    if len(sigs) != 1:
        raise RuntimeError(f"corpus source {run_id!r}: mixed run signatures ({len(sigs)})")
    la.audit_split(rows, manifest)  # both salts, fail-closed
    # seam-audit H3 (the r5teach1 class, enforced structurally instead of by memory): the
    # DECLARED generating_policy must match every row's RECORDED runtime policy. A run
    # whose rows were produced by the wrong solver can never be exported under a teacher
    # label (or vice versa) — the export refuses, whatever anyone remembers.
    for r in rows:
        pol = r.get("policy") or {}
        if not _policy_consistent(pol, generating_policy):
            raise RuntimeError(
                f"corpus source {run_id!r}: declared generating_policy "
                f"{generating_policy!r} contradicts a row's recorded policy "
                f"(model={pol.get('model')!r}, adapter_id={pol.get('adapter_id')!r}, "
                f"backend={pol.get('backend')!r}) — refusing a mislabeled corpus"
            )

    sidecars: dict = {}
    for f in sorted(out_dir.glob(f"teacher_stream_{run_id}_*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                s = _json.loads(line)
                sidecars[(s["instance_id"], s["rep"])] = s
            except (ValueError, KeyError):
                continue  # torn tail tolerated
    selected, tallies, needles = select_corpus_rows(rows)
    trace_by_key: dict = {}
    seen: dict = {}
    for row in rows:
        iid = row["instance_id"]
        trace_by_key[(iid, seen.get(iid, 0))] = row
        seen[iid] = seen.get(iid, 0) + 1

    tokenizer = tokenizer_utils.get_tokenizer(model)
    renderer = cb_renderers.get_renderer(renderer_name, tokenizer, model_name=model)
    tallies.update(
        missing_sidecar=0,
        paste_mode=0,
        think_tag=0,
        overflow_student_context=0,
        kept=0,
    )
    scan_hits: list[str] = []
    kept_rows: list[dict] = []
    datum_hash = hashlib.sha256()
    for key in sorted(selected):
        side = sidecars.get(key)
        if side is None or not side.get("message_stream"):
            tallies["missing_sidecar"] += 1
            continue
        view = ExportView(trace_by_key[key])
        turns, flags = stream_to_messages(side["message_stream"])
        if flags["think_tag"]:
            tallies["think_tag"] += 1
            raise RuntimeError(f"think-policy violation in {key} (policy: disabled, pinned)")
        if flags["paste_mode"]:
            tallies["paste_mode"] += 1
            continue
        system_text, tools = _student_context_parts(view["template_id"])
        prompt = view["prompt"]  # agent-visible input; ExportView walls gold/params
        hits = scan_input_segments(
            [system_text, prompt, *_feedback_segments(side["message_stream"])],
            needles.get(key, []),
        )
        if hits:
            scan_hits.extend(hits)
            continue
        _mi, _wt, tokens, w = render_corpus_conversation(
            view["template_id"], prompt, turns, renderer
        )
        if len(tokens) > _STUDENT_CONTEXT - _STUDENT_HEADROOM:
            tallies["overflow_student_context"] += 1
            continue
        datum_hash.update(_json.dumps([tokens, w], separators=(",", ":")).encode())
        tallies["kept"] += 1
        kept_rows.append(
            {
                "key": list(key),
                "template_id": view["template_id"],
                "reason": selected[key],
                "n_tokens": len(tokens),
                "n_trainable": sum(w),
                "messages": turns,
                "prompt": prompt,
                "system_text_sha8": hashlib.sha256(system_text.encode()).hexdigest()[:8],
            }
        )
    if scan_hits:
        raise RuntimeError(f"GOLD SCAN HIT ({len(scan_hits)}): {scan_hits[:3]} — quarantine")

    import tinker as _tinker
    import tinker_cookbook as _cb

    corpus_path = out_dir / f"corpus_{run_id}.jsonl"
    with open(corpus_path, "w", encoding="utf-8") as fh:
        for r in kept_rows:
            fh.write(_json.dumps(r) + "\n")
    corpus_manifest = {
        "artifact": f"corpus_manifest_{run_id}",
        "source_run_id": run_id,
        "source_manifest_params": manifest.params,
        "grading_contract_hash": rows[0]["grading_contract_hash"],
        "generating_policy": generating_policy,
        "tallies": tallies,
        "scan": "ZERO-HIT",
        "corpus_hash_datum_level": datum_hash.hexdigest(),
        "renderer": renderer_name,
        "tokenizer_model": model,
        "think_policy": "disabled",
        "versions": {
            "tinker": getattr(_tinker, "__version__", "?"),
            "tinker_cookbook": getattr(_cb, "__version__", "?"),
        },
        "module_hashes": module_hashes(),
        "corpus_path": corpus_path.name,
    }
    mpath = out_dir / f"corpus_manifest_{run_id}.json"
    mpath.write_text(_json.dumps(corpus_manifest, indent=2, default=str) + "\n", encoding="utf-8")
    return corpus_manifest
