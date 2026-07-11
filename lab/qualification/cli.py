"""Zero-cost operator commands for the qualification registry."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from .canonical import canonical_json_bytes, sha256_bytes, validate_canonical_bytes
from .inventory import bootstrap_draft_portfolio, expected_components, inventory_issues
from .models import EvidenceStatus, ExecutionMode, QualificationState, QualificationTrustPolicy
from .registry import QualificationRegistry, QualificationRegistryError
from .store import atomic_write


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Lab measurement qualification registry")
    parser.add_argument("--root", type=Path, default=Path("lab/qualification/artifacts/registry"))
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate inventory and qualification completeness")
    check.add_argument(
        "--as-of",
        help="historical diagnostic timestamp; requires --historical and never authorizes",
    )
    check.add_argument("--historical", action="store_true")
    check.add_argument(
        "--trusted-heads",
        type=Path,
        help="canonical externally retained component-key to event-hash checkpoint",
    )
    check.add_argument("--trust-policy", type=Path)
    check.add_argument("--trust-policy-sha256")
    check.add_argument(
        "--inventory-only",
        action="store_true",
        help="validate registration only; do not require every component to be QUALIFIED",
    )
    bootstrap = sub.add_parser("bootstrap", help="append explicit DRAFT records for every surface")
    bootstrap.add_argument("--actor", required=True)
    bootstrap.add_argument("--timestamp", required=True)
    sub.add_parser("rebuild-index", help="rebuild the non-authoritative discovery index")
    checkpoint = sub.add_parser("checkpoint-heads", help="write a checkpoint for external review")
    checkpoint.add_argument("--output", type=Path, required=True)
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        trust_policy = None
        if args.command == "check" and args.trust_policy is not None:
            if args.trust_policy_sha256 is None:
                raise ValueError("--trust-policy requires --trust-policy-sha256")
            raw_trust = args.trust_policy.read_bytes()
            canonical_trust = raw_trust[:-1] if raw_trust.endswith(b"\n") else raw_trust
            if sha256_bytes(canonical_trust) != args.trust_policy_sha256:
                raise ValueError("external trust-policy digest mismatch")
            trust_policy = validate_canonical_bytes(canonical_trust, QualificationTrustPolicy)
        elif args.command == "check" and args.trust_policy_sha256 is not None:
            raise ValueError("--trust-policy-sha256 requires --trust-policy")
        registry = QualificationRegistry(args.root, trust_policy=trust_policy)
        if args.command == "bootstrap":
            events = bootstrap_draft_portfolio(registry, actor=args.actor, timestamp=args.timestamp)
            payload = {"status": "ok", "draft_events": len(events)}
        elif args.command == "rebuild-index":
            registry.rebuild_index()
            payload = {"status": "ok", "index": str(registry.index_path)}
        elif args.command == "checkpoint-heads":
            heads = {}
            for component in expected_components():
                event = registry.current(component)
                if event is not None:
                    heads[registry.component_key(component)] = event.event_hash
            atomic_write(args.output, canonical_json_bytes(heads) + b"\n")
            payload = {"status": "ok", "checkpoint": str(args.output), "heads": len(heads)}
        else:
            if args.as_of is not None and not args.historical:
                raise ValueError("--as-of is diagnostic-only and requires --historical")
            as_of = args.as_of or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            trusted_head_values = None
            if args.trusted_heads is not None:
                raw_heads = args.trusted_heads.read_bytes()
                trusted_head_values = json.loads(raw_heads)
                if canonical_json_bytes(trusted_head_values) + b"\n" != raw_heads:
                    raise ValueError("trusted-head checkpoint must be canonical JSON with newline")
            issues = list(inventory_issues())
            missing = []
            incomplete = []
            for component in expected_components():
                event = registry.current(component)
                if event is None:
                    missing.append(
                        {
                            "kind": component.kind.value,
                            "name": component.name,
                            "version": component.version,
                        }
                    )
                    continue
                record = registry.load_record(event.record)
                required = registry.policy_for(component)
                present_evidence = {
                    item.key
                    for item in record.evidence
                    if item.status == EvidenceStatus.PRESENT and item.artifact is not None
                }
                present_approvals = {item.key for item in record.approvals}
                missing_dimensions = sorted(
                    set(required.required_evidence) - present_evidence
                )
                missing_approvals = sorted(
                    set(required.required_approvals) - present_approvals
                )
                closure_error = None
                closure_hash = None
                if event.target_state == QualificationState.QUALIFIED:
                    try:
                        if trusted_head_values is None:
                            raise QualificationRegistryError(
                                "qualified completeness requires an external trusted-head "
                                "checkpoint"
                            )
                        trusted_heads = {
                            item: trusted_head_values.get(registry.component_key(item))
                            for item in expected_components()
                        }
                        _, closure_hash = registry.resolve_effective_closure(
                            component,
                            as_of=as_of,
                            trusted_heads=trusted_heads,
                        )
                    except QualificationRegistryError as exc:
                        closure_error = str(exc)
                if (
                    event.target_state != QualificationState.QUALIFIED
                    or record.execution_mode != ExecutionMode.PRODUCTION
                    or missing_dimensions
                    or missing_approvals
                    or closure_error is not None
                ):
                    incomplete.append(
                        {
                            "kind": component.kind.value,
                            "name": component.name,
                            "version": component.version,
                            "state": event.target_state.value,
                            "execution_mode": record.execution_mode.value,
                            "missing_evidence": missing_dimensions,
                            "missing_approvals": missing_approvals,
                            "closure_error": closure_error,
                            "closure_hash": closure_hash,
                        }
                    )
            inventory_valid = not issues and not missing
            qualification_complete = inventory_valid and not incomplete
            payload = {
                "status": "ok"
                if inventory_valid
                and (args.inventory_only or (qualification_complete and not args.historical))
                else "fail",
                "inventory_valid": inventory_valid,
                "qualification_complete": qualification_complete,
                "as_of": as_of,
                "historical": args.historical,
                "issues": issues,
                "unregistered": missing,
                "incomplete": incomplete,
            }
        sys.stdout.buffer.write(canonical_json_bytes(payload) + b"\n")
        return 0 if payload["status"] == "ok" else 1
    except (QualificationRegistryError, ValueError) as exc:
        sys.stderr.write(f"qualification registry error: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
