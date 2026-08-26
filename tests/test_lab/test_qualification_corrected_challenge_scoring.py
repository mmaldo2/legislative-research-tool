from pathlib import Path

import pytest

from lab.qualification.corrected_challenge_scoring import (
    CorrectedChallengeReveal,
    score_corrected_challenges,
)
from lab.qualification.corrected_challenges import check_corrected_challenges

REPO = Path(__file__).resolve().parents[2]
REVEAL = (
    REPO
    / "lab"
    / "qualification"
    / "specs"
    / "u8_blinded_challenge_reveal_v2.json"
)
FREEZE = (
    REPO
    / "lab"
    / "qualification"
    / "challenges"
    / "corrected_v2"
    / "u8-blinded-challenge-freeze-v2.json"
)
CHECKER_COMMIT = "f212b73f6177a180591f86046f0afe196d59be4e"


def _score(observed=None):
    return score_corrected_challenges(
        reveal_payload=REVEAL.read_bytes(),
        freeze_payload=FREEZE.read_bytes(),
        expected_checker_commit=CHECKER_COMMIT,
        observed=(
            check_corrected_challenges()
            if observed is None
            else observed
        ),
    )


def test_corrected_reveal_opens_exact_frozen_commitment():
    reveal = CorrectedChallengeReveal.model_validate_json(REVEAL.read_bytes())

    assert reveal.checker_commit == CHECKER_COMMIT
    assert len(reveal.preimage.commitment_bytes()) == 2004
    assert reveal.commitment_sha256 == (
        "3867cc515ab64ff25d7d26f84d2e6847d92077b898357377085bfe7c12dd8cae"
    )


def test_corrected_checker_scores_eight_of_eight_exact():
    report = _score()

    assert report.expected_count == 8
    assert report.observed_count == 8
    assert report.exact_count == 8
    assert report.all_exact is True
    assert all(item.exact_match for item in report.entries)
    assert report.label_leakage_detected is False
    assert report.provider_calls == 0
    assert report.paid_cost_usd == 0.0
    assert report.canonical_bytes() == report.canonical_bytes()


def test_exact_scoring_has_no_posthoc_aliases():
    observed = [dict(item) for item in check_corrected_challenges()]
    observed[0]["reason_code"] = observed[0]["reason_code"] + "_alias"

    report = _score(observed)

    assert report.exact_count == 7
    assert report.all_exact is False
    assert report.entries[0].reason_code_exact_match is False


def test_reveal_cannot_name_another_checker():
    with pytest.raises(ValueError, match="another checker"):
        score_corrected_challenges(
            reveal_payload=REVEAL.read_bytes(),
            freeze_payload=FREEZE.read_bytes(),
            expected_checker_commit="0" * 40,
            observed=check_corrected_challenges(),
        )


@pytest.mark.parametrize("artifact", ["reveal", "freeze"])
def test_reveal_or_freeze_tamper_fails_closed(artifact: str):
    reveal = REVEAL.read_bytes()
    freeze = FREEZE.read_bytes()
    if artifact == "reveal":
        reveal = reveal.replace(
            b"bac338cc4ae441e33a4e541944a44e66dd5f0b90710df7bac844104182594aa0",
            b"0ac338cc4ae441e33a4e541944a44e66dd5f0b90710df7bac844104182594aa0",
        )
    else:
        freeze += b"\n"

    with pytest.raises(ValueError):
        score_corrected_challenges(
            reveal_payload=reveal,
            freeze_payload=freeze,
            expected_checker_commit=CHECKER_COMMIT,
            observed=check_corrected_challenges(),
        )


def test_observed_population_substitution_fails_closed():
    observed = list(check_corrected_challenges())[:-1]

    with pytest.raises(ValueError, match="population differs"):
        _score(observed)
