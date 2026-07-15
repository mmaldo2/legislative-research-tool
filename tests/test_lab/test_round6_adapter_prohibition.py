import pytest
from pydantic import ValidationError

from lab.qualification.experiment_spec import (
    PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH,
    AdapterBinding,
)


def test_failed_sampler_path_cannot_be_relabelled_with_a_new_adapter_id():
    with pytest.raises(ValidationError, match="cannot be relabelled"):
        AdapterBinding(
            adapter_id="innocent-new-name",
            base_model_id="Qwen/Qwen3.5-4B",
            immutable_weight_identity="a" * 64,
            provider_sampler_path=PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH,
            lineage_manifest_sha256="b" * 64,
            exposure_audit_sha256="c" * 64,
            exposure_inventory_sha256="d" * 64,
            model_visible_member_overlap_count=0,
            vote_event_overlap_count=0,
        )
