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
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field, PrivateAttr, field_validator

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
    _admission_controller: object | None = PrivateAttr(default=None)
    _admission_decision: object | None = PrivateAttr(default=None)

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
    # U6 freezes the exact expected logical population before the first row.  The
    # concrete ExperimentSpec arrives in U7; this reference binds the minimal U6
    # protocol without duplicating its predicates in untyped params.
    expected_population_file: str | None = None
    expected_population_sha256: str | None = None
    first_row_event_file: str | None = None
    first_row_event_sha256: str | None = None
    qualification_health_file: str | None = None
    qualification_health_sha256: str | None = None
    round6_registry_start_file: str | None = None
    round6_registry_start_sha256: str | None = None
    round6_run_start_file: str | None = None
    round6_run_start_sha256: str | None = None
    round6_execution_environment_file: str | None = None
    round6_execution_environment_sha256: str | None = None
    round6_attempt_registry_file: str | None = None
    round6_attempt_registry_sha256: str | None = None
    round6_run_ledger_file: str | None = None
    round6_run_ledger_sha256: str | None = None
    round6_event_journal_hashes: tuple[tuple[str, str], ...] = ()
    round6_event_checkpoint_hashes: tuple[tuple[str, str], ...] = ()
    round6_execution_receipt_file: str | None = None
    round6_execution_receipt_sha256: str | None = None
    resolved_qualification_closure_hash: str | None = None
    qualification_authority_binding_hash: str | None = None
    cell_files: list[str] = Field(default_factory=list)
    cell_file_hashes: tuple[tuple[str, str], ...] = ()
    artifact_file_hashes: tuple[tuple[str, str], ...] = ()
    cell_file_sizes: tuple[tuple[str, int], ...] = ()
    artifact_file_sizes: tuple[tuple[str, int], ...] = ()

    @field_validator(
        "experiment_spec_hash",
        "expected_population_sha256",
        "first_row_event_sha256",
        "qualification_health_sha256",
        "round6_registry_start_sha256",
        "round6_run_start_sha256",
        "round6_execution_environment_sha256",
        "round6_attempt_registry_sha256",
        "round6_run_ledger_sha256",
        "round6_execution_receipt_sha256",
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

    @field_validator(
        "expected_population_file",
        "first_row_event_file",
        "qualification_health_file",
        "round6_registry_start_file",
        "round6_run_start_file",
        "round6_execution_environment_file",
        "round6_attempt_registry_file",
        "round6_run_ledger_file",
        "round6_execution_receipt_file",
    )
    @classmethod
    def _artifact_basename(cls, value: str | None) -> str | None:
        if value is not None and (Path(value).name != value or not value):
            raise ValueError("qualification artifact names must be nonempty basenames")
        return value

    @field_validator("qualification_record_hashes", mode="before")
    @classmethod
    def _canonical_qualification_hashes(cls, value):
        if isinstance(value, dict):
            return tuple(sorted(value.items()))
        return value

    @field_validator(
        "cell_file_hashes",
        "artifact_file_hashes",
        "round6_event_journal_hashes",
        "round6_event_checkpoint_hashes",
        mode="before",
    )
    @classmethod
    def _canonical_cell_hashes(cls, value):
        if isinstance(value, dict):
            return tuple(sorted(value.items()))
        return value

    @field_validator(
        "cell_file_hashes",
        "artifact_file_hashes",
        "round6_event_journal_hashes",
        "round6_event_checkpoint_hashes",
    )
    @classmethod
    def _full_cell_hashes(cls, value: tuple[tuple[str, str], ...]):
        if value != tuple(sorted(set(value))):
            raise ValueError("cell_file_hashes must be sorted and unique")
        for name, digest in value:
            if (
                Path(name).name != name
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                raise ValueError("cell_file_hashes contains an invalid name or SHA-256")
        return value

    @field_validator("cell_file_sizes", "artifact_file_sizes", mode="before")
    @classmethod
    def _canonical_file_sizes(cls, value):
        if isinstance(value, dict):
            return tuple(sorted(value.items()))
        return value

    @field_validator("cell_file_sizes", "artifact_file_sizes")
    @classmethod
    def _valid_file_sizes(cls, value: tuple[tuple[str, int], ...]):
        if value != tuple(sorted(set(value))):
            raise ValueError("manifest file sizes must be sorted and unique")
        for name, size in value:
            if (
                Path(name).name != name
                or isinstance(size, bool)
                or not isinstance(size, int)
                or size < 0
            ):
                raise ValueError("manifest file sizes contain an invalid name or byte count")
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
                "expected_population_sha256": self.expected_population_sha256,
                "resolved_qualification_closure_hash": self.resolved_qualification_closure_hash,
                "round6_registry_start_sha256": self.round6_registry_start_sha256,
                "round6_run_start_sha256": self.round6_run_start_sha256,
                "round6_execution_environment_sha256": (self.round6_execution_environment_sha256),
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

    def verify_qualification_artifacts(self) -> None:
        artifact_hashes = dict(self.artifact_file_hashes)
        artifact_sizes = dict(self.artifact_file_sizes)
        for label, name, digest in (
            (
                "expected population",
                self.expected_population_file,
                self.expected_population_sha256,
            ),
            ("first-row event", self.first_row_event_file, self.first_row_event_sha256),
            (
                "qualification health",
                self.qualification_health_file,
                self.qualification_health_sha256,
            ),
            (
                "Round-6 registry start",
                self.round6_registry_start_file,
                self.round6_registry_start_sha256,
            ),
            (
                "Round-6 run start",
                self.round6_run_start_file,
                self.round6_run_start_sha256,
            ),
            (
                "Round-6 execution environment",
                self.round6_execution_environment_file,
                self.round6_execution_environment_sha256,
            ),
            (
                "Round-6 attempt registry",
                self.round6_attempt_registry_file,
                self.round6_attempt_registry_sha256,
            ),
            (
                "Round-6 run ledger",
                self.round6_run_ledger_file,
                self.round6_run_ledger_sha256,
            ),
            (
                "Round-6 execution receipt",
                self.round6_execution_receipt_file,
                self.round6_execution_receipt_sha256,
            ),
        ):
            if (name is None) != (digest is None):
                raise RuntimeError(f"manifest {label} binding is incomplete")
            if name is not None and (
                artifact_hashes.get(name) != digest or name not in artifact_sizes
            ):
                raise RuntimeError(f"manifest {label} binding differs from artifact closure")
        for label, entries in (
            ("Round-6 event journals", self.round6_event_journal_hashes),
            ("Round-6 event checkpoints", self.round6_event_checkpoint_hashes),
        ):
            for name, digest in entries:
                if artifact_hashes.get(name) != digest or name not in artifact_sizes:
                    raise RuntimeError(f"manifest {label} differ from artifact closure")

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

    def bind_admission(self, controller, decision, runs_dir: Path) -> None:
        from lab.qualification.admission import enforce_admission

        decision = enforce_admission(
            controller,
            decision,
            purpose=decision.request.purpose,
        )
        self._admission_controller = controller
        self._admission_decision = decision
        request = decision.request
        self.bind_qualification_authority(
            execution_mode=request.execution_mode,
            qualification_record_hashes={
                f"{item.component.kind.value}:{item.component.name}@{item.component.version}": (
                    item.record.sha256
                )
                for item in request.components
            },
            experiment_spec_hash=request.experiment_spec_hash,
            resolved_qualification_closure_hash=decision.authorization_digest,
            runs_dir=runs_dir,
        )

    def bind_expected_population(self, protocol_path: Path, runs_dir: Path) -> None:
        """Freeze the canonical U6 population protocol before any row exists.

        The protocol validator owns semantic/statistical completeness.  The
        manifest owns ordering and byte identity: a later protocol, even with
        equivalent-looking rows, requires a fresh run.
        """
        from lab.qualification.canonical import canonical_json_bytes
        from lab.qualification.health import (
            ExpectedPopulationProtocol,
            u6_load_bearing_dependencies,
        )

        protocol_path = Path(protocol_path)
        if protocol_path.resolve().parent != Path(runs_dir).resolve():
            raise ValueError("expected-population protocol must live beside its run manifest")
        payload = normalized_file_bytes(protocol_path)
        protocol = ExpectedPopulationProtocol.model_validate_json(payload)
        if canonical_json_bytes(protocol) + b"\n" != payload:
            raise ValueError("expected-population protocol is not canonical JSON")
        if protocol.run_id != self.run_id:
            raise ValueError("expected-population run_id differs from manifest")
        if self.experiment_spec_hash != protocol.experiment_spec_sha256:
            raise ValueError("expected population and manifest experiment spec disagree")
        executing_repo = Path(__file__).resolve().parent.parent
        if protocol.load_bearing_dependencies != u6_load_bearing_dependencies(executing_repo):
            raise RuntimeError("expected-population dependencies moved before the first row")
        digest = hashlib.sha256(payload).hexdigest()
        proposed = (protocol_path.name, digest)
        current = (self.expected_population_file, self.expected_population_sha256)
        if any(current) and current != proposed:
            raise RuntimeError("expected population moved; start a fresh run_id")
        if self.cell_files and current != proposed:
            raise RuntimeError("cannot bind expected population after the first cell")
        hashes = dict(self.artifact_file_hashes)
        sizes = dict(self.artifact_file_sizes)
        hashes[protocol_path.name] = digest
        sizes[protocol_path.name] = len(payload)
        self.artifact_file_hashes = tuple(sorted(hashes.items()))
        self.artifact_file_sizes = tuple(sorted(sizes.items()))
        self.expected_population_file, self.expected_population_sha256 = proposed
        if self.qualification_authority_binding_hash is not None:
            self.qualification_authority_binding_hash = self._qualification_authority_digest()
        self.save(runs_dir)

    def bind_round6_pre_request_authority(
        self,
        registry_start_path: Path,
        run_start_path: Path,
        execution_environment_path: Path,
        runs_dir: Path,
    ) -> None:
        """Persist the experiment/run roots before any Round-6 provider interaction.

        Both objects must already be content-addressed inputs to the production admission.
        This method refuses recovery after a spend reservation, cell append, or first-row event;
        the authority cannot be reconstructed after observing model behavior.
        """

        from lab.qualification.admission import AdmissionPurpose, enforce_admission
        from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
        from lab.qualification.experiment_spec import ExecutionEnvironmentClosure
        from lab.qualification.round6_execution import ExperimentRegistryStart, RunStart

        if self.execution_mode != ExecutionMode.PRODUCTION:
            raise RuntimeError("Round-6 pre-request authority requires production admission")
        if self._admission_controller is None or self._admission_decision is None:
            raise RuntimeError("Round-6 pre-request authority lacks retained admission")
        self._admission_decision = enforce_admission(
            self._admission_controller,
            self._admission_decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
        )
        root = Path(runs_dir).resolve()
        paths = (
            Path(registry_start_path),
            Path(run_start_path),
            Path(execution_environment_path),
        )
        if any(path.resolve().parent != root for path in paths):
            raise ValueError("Round-6 authority files must live beside the run manifest")
        if self.cell_files or self.first_row_event_sha256 is not None:
            raise RuntimeError("cannot reconstruct Round-6 authority after a persisted row")
        if any(path.stat().st_size for path in root.glob("spend_*.jsonl")):
            raise RuntimeError("cannot bind Round-6 authority after a spend reservation")

        registry_payload = paths[0].read_bytes()
        run_payload = paths[1].read_bytes()
        environment_payload = paths[2].read_bytes()
        registry = ExperimentRegistryStart.model_validate_json(registry_payload)
        run_start = RunStart.model_validate_json(run_payload)
        environment = ExecutionEnvironmentClosure.model_validate_json(environment_payload)
        if canonical_json_bytes(registry) + b"\n" != registry_payload:
            raise ValueError("Round-6 registry start is not canonical JSON")
        if canonical_json_bytes(run_start) + b"\n" != run_payload:
            raise ValueError("Round-6 run start is not canonical JSON")
        if canonical_json_bytes(environment) + b"\n" != environment_payload:
            raise ValueError("Round-6 execution environment is not canonical JSON")
        if (
            registry.experiment_spec_sha256 != self.experiment_spec_hash
            or run_start.experiment_spec_sha256 != self.experiment_spec_hash
            or environment.experiment_spec_sha256 != self.experiment_spec_hash
            or registry.execution_environment_sha256 != environment.closure_sha256
            or run_start.execution_environment_sha256 != environment.closure_sha256
            or run_start.registry_start_sha256 != registry.digest()
            or run_start.run_id != self.run_id
            or run_start.expected_request_count != registry.expected_request_count
            or run_start.expected_request_set_sha256 != registry.expected_request_set_sha256
        ):
            raise RuntimeError("Round-6 pre-request authority differs from the manifest or spec")
        admitted = {
            (item.sha256, item.size_bytes)
            for item in self._admission_decision.request.input_artifacts
        }
        for payload, label in (
            (registry_payload, "registry"),
            (run_payload, "run start"),
            (environment_payload, "execution environment"),
        ):
            if (sha256_bytes(payload), len(payload)) not in admitted:
                raise RuntimeError(f"Round-6 {label} was not retained by production admission")

        proposed = (
            (paths[0].name, sha256_bytes(registry_payload)),
            (paths[1].name, sha256_bytes(run_payload)),
            (paths[2].name, sha256_bytes(environment_payload)),
        )
        current = (
            (self.round6_registry_start_file, self.round6_registry_start_sha256),
            (self.round6_run_start_file, self.round6_run_start_sha256),
            (
                self.round6_execution_environment_file,
                self.round6_execution_environment_sha256,
            ),
        )
        if any(any(item) for item in current) and current != proposed:
            raise RuntimeError("Round-6 pre-request authority moved; use a fresh experiment ID")
        hashes = dict(self.artifact_file_hashes)
        sizes = dict(self.artifact_file_sizes)
        for path, (_, digest), payload in zip(
            paths,
            proposed,
            (registry_payload, run_payload, environment_payload),
            strict=True,
        ):
            hashes[path.name] = digest
            sizes[path.name] = len(payload)
        self.artifact_file_hashes = tuple(sorted(hashes.items()))
        self.artifact_file_sizes = tuple(sorted(sizes.items()))
        (
            self.round6_registry_start_file,
            self.round6_registry_start_sha256,
        ) = proposed[0]
        self.round6_run_start_file, self.round6_run_start_sha256 = proposed[1]
        (
            self.round6_execution_environment_file,
            self.round6_execution_environment_sha256,
        ) = proposed[2]
        self.qualification_authority_binding_hash = self._qualification_authority_digest()
        self.save(runs_dir)

    def bind_round6_execution_closure(
        self,
        attempt_registry_path: Path,
        ledger_paths: tuple[Path, ...],
        journal_paths: tuple[Path, ...],
        execution_receipt_path: Path,
        expected_requests,
        runs_dir: Path,
    ) -> None:
        """Validate and bind the complete attempt history after its terminal event."""

        from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
        from lab.qualification.round6_execution import (
            ExecutionValidationReceipt,
            ExperimentAttemptRegistry,
            ExperimentRegistryStart,
            RunLedger,
            RunStart,
            load_event_journal,
            validate_round6_execution,
        )

        if (
            self.round6_registry_start_sha256 is None
            or self.round6_run_start_sha256 is None
            or self.round6_execution_environment_sha256 is None
            or self.round6_execution_environment_file is None
        ):
            raise RuntimeError("Round-6 completion lacks the pre-request manifest authority")
        root = Path(runs_dir).resolve()
        ledger_paths = tuple(Path(path) for path in ledger_paths)
        journal_paths = tuple(Path(path) for path in journal_paths)
        checkpoint_paths = tuple(
            path.with_name(path.name + ".checkpoint.json") for path in journal_paths
        )
        all_paths = (
            Path(attempt_registry_path),
            *ledger_paths,
            *journal_paths,
            *checkpoint_paths,
            Path(execution_receipt_path),
        )
        if (
            not ledger_paths
            or len(journal_paths) != len(ledger_paths)
            or any(path.resolve().parent != root for path in all_paths)
        ):
            raise ValueError("Round-6 execution artifacts must live beside the run manifest")
        payloads = tuple(path.read_bytes() for path in all_paths)
        registry = ExperimentAttemptRegistry.model_validate_json(payloads[0])
        ledgers = tuple(RunLedger.model_validate_json(path.read_bytes()) for path in ledger_paths)
        receipt = ExecutionValidationReceipt.model_validate_json(payloads[-1])
        models = (registry, *ledgers, receipt)
        model_payloads = (payloads[0], *(path.read_bytes() for path in ledger_paths), payloads[-1])
        for model, payload in zip(models, model_payloads, strict=True):
            if canonical_json_bytes(model) + b"\n" != payload:
                raise ValueError("Round-6 execution closure contains noncanonical JSON")
        journal_snapshots = tuple(load_event_journal(path) for path in journal_paths)
        if tuple(item.to_run_ledger() for item in journal_snapshots) != ledgers:
            raise RuntimeError("Round-6 derived ledgers differ from durable event journals")
        derived = validate_round6_execution(registry, ledgers, tuple(expected_requests))
        if derived != receipt:
            raise RuntimeError(
                "Round-6 execution receipt differs from the complete attempt history"
            )
        bound_registry_payload = (root / self.round6_registry_start_file).read_bytes()
        bound_run_payload = (root / self.round6_run_start_file).read_bytes()
        bound_environment_payload = (root / self.round6_execution_environment_file).read_bytes()
        bound_registry = ExperimentRegistryStart.model_validate_json(bound_registry_payload)
        bound_run_start = RunStart.model_validate_json(bound_run_payload)
        if sha256_bytes(bound_environment_payload) != self.round6_execution_environment_sha256:
            raise RuntimeError("Round-6 execution environment moved after pre-request binding")
        if (
            ledgers[0].start.run_id != self.run_id
            or receipt.run_id != ledgers[-1].start.run_id
            or receipt.experiment_spec_sha256 != self.experiment_spec_hash
            or receipt.registry_start_sha256 != bound_registry.digest()
            or ledgers[0].start != bound_run_start
            or receipt.execution_environment_sha256 != bound_registry.execution_environment_sha256
        ):
            raise RuntimeError("Round-6 execution closure differs from pre-request authority")

        hashes = dict(self.artifact_file_hashes)
        sizes = dict(self.artifact_file_sizes)
        for path, payload in zip(all_paths, payloads, strict=True):
            hashes[path.name] = sha256_bytes(payload)
            sizes[path.name] = len(payload)
        proposed_journals = tuple(
            sorted((path.name, sha256_bytes(path.read_bytes())) for path in journal_paths)
        )
        proposed_checkpoints = tuple(
            sorted((path.name, sha256_bytes(path.read_bytes())) for path in checkpoint_paths)
        )
        proposed_closure = (
            all_paths[0].name,
            sha256_bytes(payloads[0]),
            ledger_paths[-1].name,
            sha256_bytes(ledger_paths[-1].read_bytes()),
            all_paths[-1].name,
            sha256_bytes(payloads[-1]),
            proposed_journals,
            proposed_checkpoints,
        )
        current_closure = (
            self.round6_attempt_registry_file,
            self.round6_attempt_registry_sha256,
            self.round6_run_ledger_file,
            self.round6_run_ledger_sha256,
            self.round6_execution_receipt_file,
            self.round6_execution_receipt_sha256,
            self.round6_event_journal_hashes,
            self.round6_event_checkpoint_hashes,
        )
        if any(current_closure[:6]) and current_closure != proposed_closure:
            raise RuntimeError("Round-6 terminal execution closure cannot be rebound")
        self.artifact_file_hashes = tuple(sorted(hashes.items()))
        self.artifact_file_sizes = tuple(sorted(sizes.items()))
        self.round6_attempt_registry_file = all_paths[0].name
        self.round6_attempt_registry_sha256 = sha256_bytes(payloads[0])
        self.round6_run_ledger_file = ledger_paths[-1].name
        self.round6_run_ledger_sha256 = sha256_bytes(ledger_paths[-1].read_bytes())
        self.round6_event_journal_hashes = proposed_journals
        self.round6_event_checkpoint_hashes = proposed_checkpoints
        self.round6_execution_receipt_file = all_paths[-1].name
        self.round6_execution_receipt_sha256 = sha256_bytes(payloads[-1])
        self.save(runs_dir)

    def bind_qualification_health(self, health_path: Path, runs_dir: Path) -> None:
        """Bind an immutable U6 health result; analyzers still recompute it."""
        from lab.qualification.canonical import canonical_json_bytes
        from lab.qualification.health import QualificationHealthArtifact

        health_path = Path(health_path)
        payload = normalized_file_bytes(health_path)
        health = QualificationHealthArtifact.model_validate_json(payload)
        if canonical_json_bytes(health) + b"\n" != payload:
            raise ValueError("qualification health artifact is not canonical JSON")
        if health.run_id != self.run_id:
            raise ValueError("qualification health run_id differs from manifest")
        if health.expected_population_sha256 != self.expected_population_sha256:
            raise ValueError("qualification health population authority differs from manifest")
        digest = hashlib.sha256(payload).hexdigest()
        proposed = (health_path.name, digest)
        current = (self.qualification_health_file, self.qualification_health_sha256)
        if any(current) and current != proposed:
            raise RuntimeError("qualification health artifact moved")
        hashes = dict(self.artifact_file_hashes)
        sizes = dict(self.artifact_file_sizes)
        hashes[health_path.name] = digest
        sizes[health_path.name] = len(payload)
        self.artifact_file_hashes = tuple(sorted(hashes.items()))
        self.artifact_file_sizes = tuple(sorted(sizes.items()))
        self.qualification_health_file, self.qualification_health_sha256 = proposed
        self.save(runs_dir)

    @staticmethod
    def path_for(run_id: str, runs_dir: Path) -> Path:
        return runs_dir / f"manifest_{run_id}.json"

    def save(self, runs_dir: Path) -> None:
        """Persist (idempotent). Called at start and after each appended cell file."""
        if self._admission_controller is not None:
            from lab.qualification.admission import enforce_admission

            self._admission_decision = enforce_admission(
                self._admission_controller,
                self._admission_decision,
                purpose=self._admission_decision.request.purpose,
            )
        if self.execution_mode == ExecutionMode.PRODUCTION:
            if self.qualification_authority_binding_hash is None:
                raise RuntimeError("production manifest lacks a frozen qualification authority")
            if self.qualification_authority_binding_hash != self._qualification_authority_digest():
                raise RuntimeError(
                    "production manifest qualification authority moved after binding"
                )
        self.verify_qualification_artifacts()
        runs_dir.mkdir(parents=True, exist_ok=True)
        payload = (self.model_dump_json(indent=2) + "\n").encode("utf-8")
        atomic_write(self.path_for(self.run_id, runs_dir), payload)

    def add_cell(self, cell_path: Path, runs_dir: Path) -> None:
        """Append a completed cell's filename and re-persist (crash-safe incremental write)."""
        protocol = None
        if self.expected_population_file is not None:
            from lab.qualification.health import ExpectedPopulationProtocol

            protocol_path = runs_dir / self.expected_population_file
            protocol = ExpectedPopulationProtocol.model_validate_json(protocol_path.read_bytes())
            if cell_path.name not in protocol.declared_files:
                raise RuntimeError(
                    f"cell {cell_path.name!r} is absent from the frozen expected population"
                )
        if cell_path.name not in self.cell_files:
            self.cell_files.append(cell_path.name)
        payload = normalized_file_bytes(cell_path)
        hashes = dict(self.cell_file_hashes)
        sizes = dict(self.cell_file_sizes)
        hashes[cell_path.name] = hashlib.sha256(payload).hexdigest()
        sizes[cell_path.name] = len(payload)
        self.cell_file_hashes = tuple(sorted(hashes.items()))
        self.cell_file_sizes = tuple(sorted(sizes.items()))
        if protocol is not None and payload and self.first_row_event_sha256 is None:
            from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
            from lab.qualification.health import FirstRowEvent
            from lab.qualification.store import atomic_write
            from lab.trace import TraceRecord

            first_line = payload.splitlines(keepends=True)[0]
            if not first_line.endswith(b"\n"):
                raise RuntimeError("first persisted row is torn")
            row_payload = first_line[:-1]
            row = TraceRecord.model_validate_json(row_payload)
            if canonical_json_bytes(row) != row_payload:
                raise RuntimeError("first persisted row is noncanonical")
            stable_event = {
                "run_id": self.run_id,
                "expected_row_sha256": protocol.first_expected_row_sha256,
                "row_sha256": sha256_bytes(row_payload),
                "expected_population_sha256": self.expected_population_sha256,
                "experiment_spec_sha256": self.experiment_spec_hash,
                "dependency_digest": protocol.first_row_dependency_digest,
            }
            event_name = (
                "qualification_first_row_"
                f"{hashlib.sha256(self.run_id.encode()).hexdigest()[:16]}.json"
            )
            event_path = runs_dir / event_name
            if event_path.exists():
                event_payload = event_path.read_bytes()
                event = FirstRowEvent.model_validate_json(event_payload)
                if canonical_json_bytes(event) + b"\n" != event_payload:
                    raise RuntimeError("first-row recovery event is noncanonical")
                for key, value in stable_event.items():
                    if getattr(event, key) != value:
                        raise RuntimeError("first-row recovery event has divergent authority")
            else:
                event = FirstRowEvent(
                    **stable_event,
                    observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                event_payload = canonical_json_bytes(event) + b"\n"
                atomic_write(event_path, event_payload)
            event_sha = sha256_bytes(event_payload)
            artifact_hashes = dict(self.artifact_file_hashes)
            artifact_sizes = dict(self.artifact_file_sizes)
            artifact_hashes[event_name] = event_sha
            artifact_sizes[event_name] = len(event_payload)
            self.artifact_file_hashes = tuple(sorted(artifact_hashes.items()))
            self.artifact_file_sizes = tuple(sorted(artifact_sizes.items()))
            self.first_row_event_file = event_name
            self.first_row_event_sha256 = event_sha
        self.save(runs_dir)

    def add_artifact(self, artifact_path: Path, runs_dir: Path) -> None:
        payload = normalized_file_bytes(artifact_path)
        hashes = dict(self.artifact_file_hashes)
        sizes = dict(self.artifact_file_sizes)
        hashes[artifact_path.name] = hashlib.sha256(payload).hexdigest()
        sizes[artifact_path.name] = len(payload)
        self.artifact_file_hashes = tuple(sorted(hashes.items()))
        self.artifact_file_sizes = tuple(sorted(sizes.items()))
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
        manifest.verify_qualification_artifacts()
        if manifest.execution_mode is not None:
            hashes = dict(manifest.cell_file_hashes)
            sizes = dict(manifest.cell_file_sizes)
            if set(hashes) != set(manifest.cell_files):
                raise RuntimeError("manifest cell files are not exactly hash-bound")
            if sizes and set(sizes) != set(hashes):
                raise RuntimeError("manifest cell file sizes are not exactly bound")
            for name in manifest.cell_files:
                cell = runs_dir / name
                payload = normalized_file_bytes(cell) if cell.exists() else None
                if (
                    payload is None
                    or hashlib.sha256(payload).hexdigest() != hashes[name]
                    or (sizes and len(payload) != sizes[name])
                ):
                    raise RuntimeError(f"manifest cell hash mismatch for {name!r}")
            artifact_sizes = dict(manifest.artifact_file_sizes)
            artifact_hashes = dict(manifest.artifact_file_hashes)
            if artifact_sizes and set(artifact_sizes) != set(artifact_hashes):
                raise RuntimeError("manifest artifact file sizes are not exactly bound")
            for name, digest in manifest.artifact_file_hashes:
                artifact = runs_dir / name
                payload = normalized_file_bytes(artifact) if artifact.exists() else None
                if (
                    payload is None
                    or hashlib.sha256(payload).hexdigest() != digest
                    or (artifact_sizes and len(payload) != artifact_sizes[name])
                ):
                    raise RuntimeError(f"manifest artifact hash mismatch for {name!r}")
        return manifest
