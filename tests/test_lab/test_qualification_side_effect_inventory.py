import asyncio
import importlib
import inspect
from pathlib import Path

from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.side_effect_inventory import (
    INTERNAL_SIDE_EFFECT_MODULES,
    SIDE_EFFECT_ENTRYPOINTS,
)


def _resolve(module_name, qualname):
    value = importlib.import_module(module_name)
    for part in qualname.split("."):
        value = getattr(value, part)
    return value


def test_every_inventory_entry_resolves_and_names_central_admission():
    keys = [(entry.module, entry.qualname) for entry in SIDE_EFFECT_ENTRYPOINTS]
    assert len(keys) == len(set(keys))
    for entry in SIDE_EFFECT_ENTRYPOINTS:
        source = inspect.getsource(_resolve(entry.module, entry.qualname))
        if entry.strategy == "retired":
            assert "AdmissionDeniedError" in source, entry
        elif entry.strategy == "complete_launch":
            assert "enforce_runtime_components" in source, entry
        else:
            assert "enforce_admission" in source or "_enforce_run_admission" in source, entry


def test_side_effect_primitive_modules_are_classified():
    root = Path(__file__).resolve().parents[2]
    markers = (
        "atomic_write(",
        "ServiceClient(",
        "run_agentic_chat(",
        "async for msg in query(",
        "client.messages.create(",
        "write_trace(",
    )
    discovered = set()
    paths = (*root.glob("lab/**/*.py"), root / "src/services/chat_service.py")
    for path in paths:
        if path.name == "side_effect_inventory.py":
            continue
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in markers):
            discovered.add(".".join(path.relative_to(root).with_suffix("").parts))
    classified = {entry.module for entry in SIDE_EFFECT_ENTRYPOINTS} | INTERNAL_SIDE_EFFECT_MODULES
    assert discovered <= classified, (
        f"unclassified side-effect modules: {sorted(discovered - classified)}"
    )


def test_u7_compatibility_classifications_are_explicit():
    publish_claim = next(
        entry
        for entry in SIDE_EFFECT_ENTRYPOINTS
        if (entry.module, entry.qualname)
        == ("lab.qualification.claim_reporting", "publish_claim")
    )
    assert publish_claim.strategy == "retired"
    assert "lab.qualification.build_round6_u7r2_spec" in INTERNAL_SIDE_EFFECT_MODULES


def test_unregistered_quote_probe_paid_entrypoint_is_retired():
    from lab.experiments.quote_discrimination_probe import main

    try:
        asyncio.run(main())
    except AdmissionDeniedError as exc:
        assert "retired" in str(exc)
    else:
        raise AssertionError("unregistered paid probe did not refuse")
