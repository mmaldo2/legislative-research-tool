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
    """Round-3 golden pins of the NORMALIZED hash values (see trace.normalized_file_bytes).

    Provenance, spelled out because a moved pin is a review red flag: the v2 as-run stamps
    (r2rbrief manifest) were contract d5f081af... / content aa61268f..., computed over the
    Windows working tree's ACCIDENTAL line-ending mix at run time ({scoring,graders,grounding}
    LF-fresh, {templates,generate,precompute} CRLF-smudged). The post-PR#55 checkout re-smudged
    the contract files (core.autocrlf=true) and silently moved the raw-byte contract hash with
    ZERO content change — git's last contract-file commit remains 33a2dd8, THE declared v2 bump.
    The round-3 apparatus fix hashes CRLF-normalized content, which is checkout-invariant but
    reproduces neither mixed-state stamp; these pins are the one-time re-reference of the SAME
    contract/content under normalized hashing. Changing either value below without a declared
    contract/content event is the exact cheat this file exists to catch."""

    def test_grading_contract_hash_golden(self):
        assert trace.grading_contract_hash() == (
            "094ee8c420106b2ab51500b76ae24ddd9bf700cf68d2e1c9ce922f244162da56"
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
