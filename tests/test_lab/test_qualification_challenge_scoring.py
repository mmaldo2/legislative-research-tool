from pathlib import Path

import pytest

from lab.qualification.challenge_scoring import score_blinded_challenges
from lab.qualification.challenges import check_blinded_challenges

REPO = Path(__file__).resolve().parents[2]
CHALLENGES = REPO / "lab" / "qualification" / "challenges"
REVEAL = REPO / "lab" / "qualification" / "specs" / "u8_blinded_challenge_reveal_v1.json"
CHECKER_COMMIT = "3ae9b2bc6012d02ac353dc19fb25ff158c990c84"


def test_frozen_checker_is_scored_exactly_without_posthoc_aliases():
    observed = check_blinded_challenges(CHALLENGES)
    report = score_blinded_challenges(
        reveal_payload=REVEAL.read_bytes(),
        expected_checker_commit=CHECKER_COMMIT,
        observed=observed,
    )

    assert report.observed_count == 8
    assert report.exact_count == sum(item.exact_match for item in report.entries)
    assert report.all_exact is False
    assert report.provider_calls == 0
    assert report.paid_cost_usd == 0.0
    assert report.canonical_bytes() == report.canonical_bytes()


def test_reveal_cannot_name_another_checker():
    observed = check_blinded_challenges(CHALLENGES)
    with pytest.raises(ValueError, match="another checker"):
        score_blinded_challenges(
            reveal_payload=REVEAL.read_bytes(),
            expected_checker_commit="0" * 40,
            observed=observed,
        )


def test_reveal_commitment_tamper_is_rejected():
    observed = check_blinded_challenges(CHALLENGES)
    tampered = REVEAL.read_bytes().replace(
        b"9b8c2f980325a5a6d854e81b94b653de057a59c1f58807a2302edc0997cd2659",
        b"0b8c2f980325a5a6d854e81b94b653de057a59c1f58807a2302edc0997cd2659",
    )
    with pytest.raises(ValueError, match="does not open"):
        score_blinded_challenges(
            reveal_payload=tampered,
            expected_checker_commit=CHECKER_COMMIT,
            observed=observed,
        )
