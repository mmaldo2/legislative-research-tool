"""Must-fire test for the unavailable qualification-row boundary."""

import pytest

from lab.qualification.round6_row_verification import (
    Round6RowVerificationError,
    verify_round6_qualification_rows,
)


def test_qualification_row_entry_point_is_unconditionally_unavailable() -> None:
    with pytest.raises(Round6RowVerificationError, match="structurally distinct provenance"):
        verify_round6_qualification_rows()
    with pytest.raises(Round6RowVerificationError, match="structurally distinct provenance"):
        verify_round6_qualification_rows(untrusted_production_matrix=object())
