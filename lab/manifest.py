"""The run manifest -- the ONE schema shared by the matrix driver (writer) and lift_analysis (read).

A matrix run (ablation.run_matrix) writes `RUNS_DIR/manifest_<run_id>.json` so the analysis knows
EXACTLY which per-cell trace files belong to the run (deterministic provenance, not a fragile
timestamp glob over a dir that already holds dozens of files). It is written CRASH-SAFE: the param
block + the pinned hashes + the pre-registration doc SHA are persisted at run START, and each cell
file path is appended (and re-persisted) as that cell completes -- so a late failure in a long,
expensive sequential run still leaves an analyzable partial manifest.

Modeled with Pydantic (like TraceRecord/RunContext in trace.py) so writer and reader reference ONE
definition, not a hand-rolled dict on each side. NON-FROZEN: this file is in NEITHER frozen hash.
"""

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from lab.qualification.canonical import sha256_digest
from lab.qualification.models import ExecutionMode
from lab.qualification.store import atomic_write
from lab.trace import normalized_file_bytes

# Round 2R provenance: modules whose bytes matter to a run's integrity but sit in NEITHER frozen
# hash — the lift gold SQL (lift_instances), the grounding reconciler (pre-freeze drafts must be
# attributable), and the harness/solver surface (HarnessForge: trajectories reused as training
# data must be attributable to the harness that produced them). Manifest-level, not TraceRecord:
# a manifest maps to its cell files, which is attribution enough this round.
# Round 3 adds the harness frame (walled interceptor/guards) + the loop-editable mechanism
# registry. NB: growing this tuple makes every OLDER manifest non-resumable by construction
# (stamp_hashes equality) — deliberate; pre-round-3 baselines are reference NUMBERS, not
# resumable runs.
# Round 4 grows it ONCE (panel: the training-code bytes that determine what an adapter IS must
# be in the provenance chain — REV SHAs cover declared hyperparameters, not implementations):
# the open-model driver, the train/eval salt owner, the corpus curation/export, and the
# training-run assembly. Same deliberate side effect: pre-round-4 manifests non-resumable.
# (token_sidecar.py joins in a SECOND declared growth at Phase-5 entry iff RLVR triggers.)
# Round 5 Phase-B declared growth (plan D5): ablation.py holds the cell-draw logic
# (twin-inclusive gates, D12) — run-assembly bytes that determine what a gate MEASURES were a
# provenance hole (panel M1); arm_registry.py maps adapter_id -> weights, i.e. what a trained
# arm IS. The round-5 RLVR-branch growth (token_sidecar.py + rl_loop.py) lands at the second
# declared freeze iff that branch is selected — never here.
_MODULE_HASH_FILES = (
    "experiments/lift_instances.py",
    "grounding.py",
    "solvers.py",
    "harness_frame.py",
    "harness_mechanisms.py",
    "openmodel_driver.py",
    "experiments/train_split.py",
    "experiments/sft_corpus.py",
    "experiments/tinker_runs.py",
    "ablation.py",
    "experiments/arm_registry.py",
)


# Round 5 (plan D9): the data-state marker. The person_party_spans rebuild moves DB state that
# frozen gold SQL reads with NEITHER contract nor content hash moving — every round-5 manifest
# therefore carries the rebuild artifact's identity so instance sets generated pre/post rebuild
# are distinguishable. ONE committed artifact + THIS one helper (never bespoke per-manifest
# plumbing); absent artifact -> None (pre-round-5 state, recorded as such).
_DATA_STATE_ARTIFACT = "round5_rebuild_state.json"


def data_state_marker(runs_dir: Path) -> dict | None:
    p = Path(runs_dir) / _DATA_STATE_ARTIFACT
    if not p.exists():
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    return {k: doc[k] for k in ("rebuild_ts", "person_party_spans_rows", "overrides_applied")}


def module_hashes() -> dict[str, str]:
    # content-normalized (CRLF->LF) like the frozen hashes: a Windows autocrlf re-smudge on
    # checkout must never read as "the module moved mid-run" (see trace.normalized_file_bytes).
    lab_dir = Path(__file__).resolve().parent
    return {
        name: hashlib.sha256(normalized_file_bytes(lab_dir / name)).hexdigest()
        for name in _MODULE_HASH_FILES
    }


class RunManifest(BaseModel):
    run_id: str
    params: dict  # {models, surfaces, templates, n, repeats, caps...} -- the run's pinned knobs
    rollout_seed: int  # ablation's --seed (instance sampling); the bootstrap seed lives in the
    # analysis artifact, NOT here (it is chosen at analysis time, not run time).
    prereg_doc_sha: str | None = None  # the committed pre-registration doc blob/commit SHA (anchor)
    # Stamped from the RunContext once prepare_run runs (before this run's first cell); None until
    # then so the manifest can be created + persisted at the very start (crash-safe param block).
    grading_contract_hash: str | None = None
    content_hash: str | None = None
    dataset_fingerprint: dict = {}
    module_hashes: dict = {}  # non-frozen-module provenance (see _MODULE_HASH_FILES)
    # Qualification authority references are additive for historical-manifest compatibility.
    # U2 makes them mandatory at production admission; U1 only gives them a typed provenance home.
    execution_mode: ExecutionMode | None = None
    qualification_record_hashes: tuple[tuple[str, str], ...] = ()
    experiment_spec_hash: str | None = None
    resolved_qualification_closure_hash: str | None = None
    qualification_authority_binding_hash: str | None = None
    cell_files: list[str] = Field(default_factory=list)

    @field_validator(
        "experiment_spec_hash",
        "resolved_qualification_closure_hash",
        "qualification_authority_binding_hash",
    )
    @classmethod
    def _full_spec_hash(cls, value: str | None) -> str | None:
        if value is not None and (
            len(value) != 64 or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError("experiment_spec_hash must be a full lowercase SHA-256")
        return value

    @field_validator("qualification_record_hashes", mode="before")
    @classmethod
    def _canonical_qualification_hashes(cls, value):
        if isinstance(value, dict):
            return tuple(sorted(value.items()))
        return value

    @field_validator("qualification_record_hashes")
    @classmethod
    def _full_qualification_hashes(
        cls, value: tuple[tuple[str, str], ...]
    ) -> tuple[tuple[str, str], ...]:
        if value != tuple(sorted(set(value))):
            raise ValueError("qualification_record_hashes must be sorted and unique")
        invalid = [
            name
            for name, digest in value
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
        ]
        if invalid:
            raise ValueError(
                "qualification_record_hashes must contain full lowercase SHA-256 values; "
                f"invalid keys={sorted(invalid)}"
            )
        return value

    def _qualification_authority_digest(self) -> str:
        return sha256_digest(
            {
                "execution_mode": self.execution_mode,
                "qualification_record_hashes": self.qualification_record_hashes,
                "experiment_spec_hash": self.experiment_spec_hash,
                "resolved_qualification_closure_hash": self.resolved_qualification_closure_hash,
            }
        )

    def verify_qualification_authority(self) -> None:
        if self.execution_mode != ExecutionMode.PRODUCTION:
            return
        if (
            not self.qualification_record_hashes
            or self.experiment_spec_hash is None
            or self.resolved_qualification_closure_hash is None
            or self.qualification_authority_binding_hash is None
        ):
            raise RuntimeError("production manifest has incomplete qualification authority")
        if self.qualification_authority_binding_hash != self._qualification_authority_digest():
            raise RuntimeError("production manifest qualification authority hash is invalid")

    def stamp_hashes(self, ctx, runs_dir: Path) -> None:
        """Record the run's contract/content hashes + dataset fingerprint from the RunContext and
        persist. Idempotent for a SAME-VALUE restamp (run_matrix re-stamps per template) but an
        ENFORCED precondition against movement: resuming after the grading contract, the content,
        the dataset, or a stamped module has moved would silently mix incomparable cells under one
        run_id and fail only at analysis, after burning budget (the v1/v2 --resume footgun).
        Fail-fast here: the remedy is a FRESH run_id, never an override."""
        new = {
            "grading_contract_hash": ctx.grading_contract_hash,
            "content_hash": ctx.content_hash,
            "dataset_fingerprint": dict(ctx.dataset_fingerprint),
            "module_hashes": module_hashes(),
        }
        for field, value in new.items():
            old = getattr(self, field)
            if old and old != value:
                raise RuntimeError(
                    f"run {self.run_id!r}: {field} moved since this manifest was stamped "
                    f"(stored {old!r} != current {value!r}). The contract/content/dataset/module "
                    f"surface changed mid-run -- do not resume; start a fresh run_id."
                )
        self.grading_contract_hash = new["grading_contract_hash"]
        self.content_hash = new["content_hash"]
        self.dataset_fingerprint = new["dataset_fingerprint"]
        self.module_hashes = new["module_hashes"]
        self.params.setdefault("data_state", data_state_marker(runs_dir))  # plan D9
        self.save(runs_dir)

    def bind_qualification_authority(
        self,
        *,
        execution_mode: ExecutionMode,
        qualification_record_hashes: dict[str, str],
        experiment_spec_hash: str,
        resolved_qualification_closure_hash: str,
        runs_dir: Path,
    ) -> None:
        """Freeze authority provenance once; retries may repeat only byte-identical values."""
        proposed = {
            "execution_mode": execution_mode,
            "qualification_record_hashes": qualification_record_hashes,
            "experiment_spec_hash": experiment_spec_hash,
            "resolved_qualification_closure_hash": resolved_qualification_closure_hash,
        }
        validated = type(self).model_validate({**self.model_dump(), **proposed})
        if execution_mode == ExecutionMode.PRODUCTION and (
            not validated.qualification_record_hashes
            or validated.experiment_spec_hash is None
            or validated.resolved_qualification_closure_hash is None
        ):
            raise ValueError("production authority binding must be complete and nonempty")
        for field, value in proposed.items():
            old = getattr(self, field)
            neutral = old is None or old == {} or old == ()
            if not neutral and old != getattr(validated, field):
                raise RuntimeError(
                    f"run {self.run_id!r}: qualification authority field {field} moved; "
                    "start a fresh run_id"
                )
        for field in proposed:
            setattr(self, field, getattr(validated, field))
        self.qualification_authority_binding_hash = self._qualification_authority_digest()
        self.save(runs_dir)

    @staticmethod
    def path_for(run_id: str, runs_dir: Path) -> Path:
        return runs_dir / f"manifest_{run_id}.json"

    def save(self, runs_dir: Path) -> None:
        """Persist (idempotent). Called at start and after each appended cell file."""
        if self.execution_mode == ExecutionMode.PRODUCTION:
            if self.qualification_authority_binding_hash is None:
                raise RuntimeError("production manifest lacks a frozen qualification authority")
            if self.qualification_authority_binding_hash != self._qualification_authority_digest():
                raise RuntimeError(
                    "production manifest qualification authority moved after binding"
                )
        runs_dir.mkdir(parents=True, exist_ok=True)
        payload = (self.model_dump_json(indent=2) + "\n").encode("utf-8")
        atomic_write(self.path_for(self.run_id, runs_dir), payload)

    def add_cell(self, cell_path: Path, runs_dir: Path) -> None:
        """Append a completed cell's filename and re-persist (crash-safe incremental write)."""
        self.cell_files.append(cell_path.name)
        self.save(runs_dir)

    @classmethod
    def load(cls, run_id: str, runs_dir: Path) -> "RunManifest":
        path = cls.path_for(run_id, runs_dir)
        if not path.exists():
            raise FileNotFoundError(
                f"no manifest for run_id={run_id!r} at {path} -- wrong run-id, or the run never "
                f"wrote a manifest (pre-manifest ablation files are not analyzable by run-id)"
            )
        manifest = cls.model_validate(json.loads(path.read_text()))
        manifest.verify_qualification_authority()
        return manifest
