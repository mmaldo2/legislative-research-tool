"""Append-only Gate 2 V3 pricing and authorization protocol.

V2 remains the scientific protocol.  V3 only tightens the paid-execution boundary
and updates the conservative Tinker reservation to the price verified on 2026-07-20.
"""

from __future__ import annotations

import re
from decimal import Decimal
from html import unescape
from pathlib import Path
from typing import Literal
from urllib.request import Request, urlopen

from pydantic import Field, model_validator

from .canonical import sha256_digest
from .models import AuthorityModel
from .u8b_gate2_v2_protocol import build_gate2_v2_protocol

PRICE_SOURCE_URL = "https://tinker-docs.thinkingmachines.ai/tinker/models/"
PRICE_VERIFIED_DATE = "2026-07-20"
TINKER_UNCACHED_PREFILL_PER_MTOK = Decimal("0.33000000")
TINKER_CACHED_PREFILL_PER_MTOK = Decimal("0.06600000")
TINKER_SAMPLE_PER_MTOK = Decimal("1.00500000")
TINKER_MAX_PREFILL_TOKENS = 63_488
TINKER_MAX_SAMPLED_TOKENS = 2_048
TINKER_MAX_TURNS = 20
TINKER_POSITIONS = 34
TINKER_PER_TURN_MAXIMUM_USD = (
    Decimal(TINKER_MAX_PREFILL_TOKENS) * TINKER_UNCACHED_PREFILL_PER_MTOK
    + Decimal(TINKER_MAX_SAMPLED_TOKENS) * TINKER_SAMPLE_PER_MTOK
) / Decimal(1_000_000)
TINKER_PRIMARY_MAXIMUM_USD = (
    Decimal(TINKER_POSITIONS) * Decimal(TINKER_MAX_TURNS) * TINKER_PER_TURN_MAXIMUM_USD
)
TEACHER_RESERVATION_USD = Decimal("93.60000000")
RETAINED_LIABILITY_USD = Decimal("0.80000000")
PRIMARY_EXPERIMENT_DEBIT_CAP_USD = (
    TEACHER_RESERVATION_USD + TINKER_PRIMARY_MAXIMUM_USD + RETAINED_LIABILITY_USD
)


def _money(value: Decimal) -> str:
    return format(value, "f")


class TinkerPriceCertification(AuthorityModel):
    source_url: Literal[PRICE_SOURCE_URL] = PRICE_SOURCE_URL
    verified_date: Literal[PRICE_VERIFIED_DATE] = PRICE_VERIFIED_DATE
    model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    reservation_prefill_basis: Literal["uncached"] = "uncached"
    uncached_prefill_usd_per_million_tokens: Literal["0.33000000"] = "0.33000000"
    cached_prefill_usd_per_million_tokens: Literal["0.06600000"] = "0.06600000"
    sample_usd_per_million_tokens: Literal["1.00500000"] = "1.00500000"
    maximum_prefill_tokens_per_turn: Literal[63488] = TINKER_MAX_PREFILL_TOKENS
    maximum_sampled_tokens_per_turn: Literal[2048] = TINKER_MAX_SAMPLED_TOKENS
    maximum_turns_per_episode: Literal[20] = TINKER_MAX_TURNS
    primary_positions: Literal[34] = TINKER_POSITIONS
    per_turn_maximum_usd: Literal["0.02300928"] = _money(TINKER_PER_TURN_MAXIMUM_USD)
    primary_maximum_usd: Literal["15.64631040"] = _money(TINKER_PRIMARY_MAXIMUM_USD)
    recertify_immediately_before_provider: Literal[True] = True
    price_drift_requires_new_proposal: Literal[True] = True


class Gate2V3Protocol(AuthorityModel):
    schema_version: Literal["u8b-gate2-v3-protocol/v1"] = "u8b-gate2-v3-protocol/v1"
    scientific_protocol_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pricing: TinkerPriceCertification
    primary_teacher_reservation_usd: Literal["93.60000000"] = "93.60000000"
    retained_historical_liability_usd: Literal["0.80000000"] = "0.80000000"
    primary_experiment_debit_cap_usd: Literal["110.04631040"] = _money(
        PRIMARY_EXPERIMENT_DEBIT_CAP_USD
    )
    experiment_debit_is_provider_cash_ceiling: Literal[False] = False
    unresolved_dispatch_retains_full_reservation: Literal[True] = True
    apparatus_incident_permanently_terminates_one_shot_run: Literal[True] = True
    provider_calls: Literal[0] = 0
    execution_authorized: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2V3Protocol:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 V3 protocol digest differs")
        return self


def build_gate2_v3_protocol(repo: Path) -> Gate2V3Protocol:
    values = {
        "scientific_protocol_record_sha256": build_gate2_v2_protocol(repo).record_sha256,
        "pricing": TinkerPriceCertification(),
    }
    draft = Gate2V3Protocol.model_construct(**values, record_sha256="0" * 64)
    return Gate2V3Protocol(
        **values,
        record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
    )


def recertify_tinker_pricing(payload: bytes) -> TinkerPriceCertification:
    """Fail closed unless the official model row still exposes every frozen tariff."""

    if len(payload) > 2_000_000:
        raise RuntimeError("Tinker pricing response exceeds the recertification limit")
    text = payload.decode("utf-8", errors="replace")
    matching_rows = [
        row
        for row in re.findall(r"<tr\b[^>]*>.*?</tr>", text, flags=re.IGNORECASE | re.DOTALL)
        if "Qwen/Qwen3.5-4B" in row
    ]
    if len(matching_rows) != 1:
        raise RuntimeError("official Tinker pricing lacks one exact Qwen/Qwen3.5-4B row")
    row_text = unescape(re.sub(r"<[^>]+>", " ", matching_rows[0]))
    normalized_row = " ".join(row_text.split())
    prices = tuple(re.findall(r"[$]([0-9]+(?:[.][0-9]+)?)", normalized_row))
    if "64K" not in normalized_row or prices[:3] != ("0.33", "0.066", "1.005"):
        raise RuntimeError("official Tinker pricing differs from Proposal V3")
    return TinkerPriceCertification()


def fetch_current_tinker_price_certification() -> TinkerPriceCertification:
    request = Request(PRICE_SOURCE_URL, headers={"User-Agent": "u8b-gate2-price-preflight/1"})
    with urlopen(request, timeout=30) as response:  # noqa: S310 - fixed HTTPS authority URL
        return recertify_tinker_pricing(response.read(2_000_001))


__all__ = [
    "Gate2V3Protocol",
    "PRICE_SOURCE_URL",
    "PRICE_VERIFIED_DATE",
    "PRIMARY_EXPERIMENT_DEBIT_CAP_USD",
    "TINKER_PRIMARY_MAXIMUM_USD",
    "TinkerPriceCertification",
    "build_gate2_v3_protocol",
    "fetch_current_tinker_price_certification",
    "recertify_tinker_pricing",
]
