from types import SimpleNamespace

import pytest

from lab.experiments import gold_snapshot, pair_counts
from lab.qualification.admission import AdmissionDeniedError


@pytest.mark.parametrize("module", [gold_snapshot, pair_counts])
def test_legacy_writer_denies_before_database_access(module, monkeypatch):
    monkeypatch.setattr(
        module,
        "get_connection",
        lambda: (_ for _ in ()).throw(AssertionError("database accessed before admission")),
    )
    with pytest.raises(AdmissionDeniedError):
        module.main()


@pytest.mark.parametrize(
    "module, run_id, payload_name",
    [
        (gold_snapshot, "round5-gold-snapshot", "round5_gold_snapshot_test.json"),
        (pair_counts, "round5-pair-counts", "round5_pair_counts_test.json"),
    ],
)
def test_legacy_writer_uses_admitted_labeled_publisher(
    module, run_id, payload_name, tmp_path, monkeypatch
):
    decision = SimpleNamespace(request=SimpleNamespace(run_id=run_id), diagnostic_only=True)
    output_dir = tmp_path / run_id
    output_dir.mkdir()
    published = []
    monkeypatch.setattr("sys.argv", [module.__name__, "test"])
    monkeypatch.setattr(
        "lab.qualification.diagnostic_reporting.require_diagnostic_publication",
        lambda controller, current, *, run_id: (decision, output_dir),
    )
    monkeypatch.setattr(
        "lab.qualification.diagnostic_reporting.publish_json",
        lambda path, payload, *, controller, decision: published.append((path, payload)),
    )
    monkeypatch.setattr(module, "get_connection", lambda: object())
    if module is gold_snapshot:
        monkeypatch.setattr(module, "build_snapshot", lambda _conn: {"sections": {}})
    else:
        monkeypatch.setattr(
            module,
            "build_counts",
            lambda _conn, *, tag: {"members": {}, "pairs_within_dev": {}},
        )

    module.main(admission_controller=object(), admission_decision=decision)

    assert published[0][0] == output_dir / payload_name
