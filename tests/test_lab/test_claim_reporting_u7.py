from pathlib import Path

import pytest

from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.claim_reporting import publish_claim


def test_u7_claim_publisher_fails_before_reading_or_writing(tmp_path: Path):
    missing_analysis = tmp_path / "does-not-exist.json"

    with pytest.raises(AdmissionDeniedError, match="U9 claim-release authority"):
        publish_claim(
            missing_analysis,
            claim_license={"text": "forged broader claim"},
            admission_controller=object(),
            admission_decision=object(),
            analysis_admission_controller=object(),
            analysis_admission_decision=object(),
        )

    assert not missing_analysis.exists()
    assert tuple(tmp_path.iterdir()) == ()


def test_u7_claim_publisher_cannot_be_enabled_by_omitting_authorities(tmp_path: Path):
    with pytest.raises(AdmissionDeniedError, match="U9 claim-release authority"):
        publish_claim(tmp_path / "analysis.json", claim_license={})

    assert tuple(tmp_path.iterdir()) == ()
