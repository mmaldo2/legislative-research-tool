"""Anti-cheat hash tests (no DB). The two hashes are split on purpose:

  - grading_contract_hash: graders + scoring + resolved vocab VALUES. A change is a
    review RED FLAG (someone touched how answers are scored).
  - content_hash: templates + sampler + precompute. Grows legitimately as templates are added.

These tests prove the split holds: a contract change must not masquerade as content growth,
and vice versa.
"""

import shutil

from lab import trace

# Derived from the real tuples (the golden pin lives in test_grounding.py) so this copy
# list can never go stale when a file joins a hash (as grounding.py did in REV 4.7 v2).
_CONTRACT = trace._CONTRACT_FILES
_CONTENT = trace._CONTENT_FILES


def _copy_lab(dest):
    for name in _CONTRACT + _CONTENT:
        shutil.copy(trace._LAB_DIR / name, dest / name)
    return dest


class TestStability:
    def test_hashes_are_deterministic(self):
        assert trace.grading_contract_hash() == trace.grading_contract_hash()
        assert trace.content_hash() == trace.content_hash()

    def test_contract_and_content_differ(self):
        assert trace.grading_contract_hash() != trace.content_hash()


class TestGoldenValues:
    """Golden pins of the NORMALIZED hash values (see trace.normalized_file_bytes).

    Provenance, spelled out because a moved pin is a review red flag: the v2 as-run stamps
    (r2rbrief manifest) were contract d5f081af... / content aa61268f..., computed over the
    Windows working tree's ACCIDENTAL line-ending mix at run time ({scoring,graders,grounding}
    LF-fresh, {templates,generate,precompute} CRLF-smudged). The post-PR#55 checkout re-smudged
    the contract files (core.autocrlf=true) and silently moved the raw-byte contract hash with
    ZERO content change — git's last contract-file commit remains 33a2dd8, THE declared v2 bump.
    The round-3 apparatus fix hashes CRLF-normalized content, which is checkout-invariant but
    reproduces neither mixed-state stamp; the round-3 pins (contract 094ee8c4... / content
    d731706a...) were the one-time re-reference of the SAME contract/content under normalized
    hashing. v3 (REV 4.9, Round 4, docs/plans/2026-07-05-rev4.9-round4-contract-bump.md): the
    contract pin moves ONCE for the declared `scoring.training_reward` addition — the
    training-facing reward predicate joins the hashed surface; score_verdict/passed semantics
    unchanged; the content pin DOES NOT MOVE (v3 contract: 097f30f3...). v4 (REV 5.0, Round 5,
    docs/plans/2026-07-07-rev5.0-round5-contract-bump.md, prereg blob ed4e5207 @ 38ad461): the
    contract pin moves ONCE for the declared grounding widening — set-shaped reconciliation
    (_SET_SHAPED / _claimed_set / Jaccard), two parser entries (get_member_vote_positions,
    get_vote_event) and three _RECOMPUTERS entries for the round-5 families; the fields path
    is byte-identical, pinned by the round-4 replay regression (test_rev50_grounding.py); the
    content pin again DOES NOT MOVE. v5 (REV 6.0, Round 6,
    docs/plans/2026-07-10-rev6.0-grounding-completeness-replay-prereg.md) moves the contract
    once for full-schema fields grounding: missing and extra fields now consume denominator
    mass; set reconciliation and content are unchanged. Changing either value below without a
    declared contract/content event is the exact cheat this file exists to catch."""

    def test_grading_contract_hash_golden(self):
        assert trace.grading_contract_hash() == (
            "d4e4c401c9bc4c851eb57aaa9b96cc7515d4d6675002f35fa2a64801552b7884"
        )

    def test_content_hash_golden(self):
        assert trace.content_hash() == (
            "d731706adcd9635d0460a19aed0c05700c0b099094298beec3b0ec16d89a9c3e"
        )

    def test_hashes_are_line_ending_invariant(self, tmp_path, monkeypatch):
        """The bug that forced the fix, as a regression test: re-smudging every hashed file to
        CRLF (what a Windows checkout does) must not move either hash."""
        _copy_lab(tmp_path)
        monkeypatch.setattr(trace, "_LAB_DIR", tmp_path)
        base_contract, base_content = trace.grading_contract_hash(), trace.content_hash()
        for name in _CONTRACT + _CONTENT:
            p = tmp_path / name
            p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        assert trace.grading_contract_hash() == base_contract
        assert trace.content_hash() == base_content


class TestVocabFlip:
    def test_vocab_change_flips_contract_only(self, monkeypatch):
        before_contract = trace.grading_contract_hash()
        before_content = trace.content_hash()
        monkeypatch.setattr(
            trace, "OPTION_BUCKETS", ("yea", "nay", "present", "not_voting", "EXTRA")
        )
        assert trace.grading_contract_hash() != before_contract  # red flag fires
        assert trace.content_hash() == before_content  # content untouched


class TestSourceFlip:
    def test_contract_file_change_flips_contract_only(self, tmp_path, monkeypatch):
        _copy_lab(tmp_path)
        monkeypatch.setattr(trace, "_LAB_DIR", tmp_path)
        base_contract = trace.grading_contract_hash()
        base_content = trace.content_hash()
        path = tmp_path / "graders.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# tweak\n", encoding="utf-8")
        assert trace.grading_contract_hash() != base_contract
        assert trace.content_hash() == base_content

    def test_content_file_change_flips_content_only(self, tmp_path, monkeypatch):
        _copy_lab(tmp_path)
        monkeypatch.setattr(trace, "_LAB_DIR", tmp_path)
        base_contract = trace.grading_contract_hash()
        base_content = trace.content_hash()
        path = tmp_path / "templates.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# tweak\n", encoding="utf-8")
        assert trace.content_hash() != base_content
        assert trace.grading_contract_hash() == base_contract  # contract NOT touched
