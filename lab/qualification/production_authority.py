"""Externally signed production authority; absence or drift fails closed."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, validate_canonical_bytes
from .models import (
    ArtifactRef,
    AuthorityModel,
    QualificationHeadBinding,
    QualificationState,
    QualificationTrustPolicy,
    validate_utc_timestamp,
)
from .registry import QualificationRegistry

DEFAULT_AUTHORITY_DIR = Path.home() / ".legislative-research-tool" / "authority"
DEFAULT_BUNDLE_PATH = DEFAULT_AUTHORITY_DIR / "production-authority-v1.json"
DEFAULT_ROOT_KEY_PATH = DEFAULT_AUTHORITY_DIR / "production-authority-root-ed25519.pub"
DEFAULT_REQUEST_PATH = DEFAULT_AUTHORITY_DIR / "admission-request-v1.json"


def validate_expected_root_public_key_sha256(value: str) -> str:
    """Require the operator-owned root identity before descendant code is trusted."""
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError("expected production root SHA-256 must be 64 lowercase hex")
    return value


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ProductionAuthorityBundle(AuthorityModel):
    schema_version: str = "production-authority-bundle/v1"
    registry_root: str
    repository_root: str
    repository_head: str
    trust_policy: ArtifactRef
    trusted_heads: tuple[QualificationHeadBinding, ...]
    allowed_experiment_specs: tuple[ArtifactRef, ...]
    admission_request: ArtifactRef
    issued_at: str
    expires_at: str
    signature_hex: str

    _times = field_validator("issued_at", "expires_at")(validate_utc_timestamp)

    @field_validator("repository_head")
    @classmethod
    def _git_hash(cls, value: str) -> str:
        if len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("repository_head must be a full lowercase Git SHA-1")
        return value

    @field_validator("signature_hex")
    @classmethod
    def _signature(cls, value: str) -> str:
        if len(value) != 128 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("signature_hex must encode a 64-byte Ed25519 signature")
        return value

    @model_validator(mode="after")
    def _canonical_collections(self) -> ProductionAuthorityBundle:
        head_keys = [
            (item.component.kind.value, item.component.name, item.component.version)
            for item in self.trusted_heads
        ]
        if not head_keys or head_keys != sorted(set(head_keys)):
            raise ValueError("trusted_heads must be nonempty, sorted, and unique")
        spec_keys = [
            (item.uri, item.sha256, item.size_bytes, item.media_type)
            for item in self.allowed_experiment_specs
        ]
        if not spec_keys or spec_keys != sorted(set(spec_keys)):
            raise ValueError("allowed_experiment_specs must be nonempty, sorted, and exact")
        if self.expires_at <= self.issued_at:
            raise ValueError("authority expiry must follow issuance")
        return self


def signing_payload(bundle: ProductionAuthorityBundle) -> bytes:
    return canonical_json_bytes(
        bundle.model_dump(mode="json", exclude={"signature_hex"}, exclude_none=False)
    )


def _git(repository_root: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repository_root), *args],
        check=False,
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(
            f"production authority Git check failed: git {' '.join(args)}: "
            f"{result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout


def verify_repository_clean(repository_root: Path) -> None:
    if _git(repository_root, "status", "--porcelain", "--untracked-files=all").strip():
        raise RuntimeError("production authority requires a completely clean worktree")


def _verify_spec(repository_root: Path, ref: ArtifactRef) -> None:
    relative = PurePosixPath(ref.uri)
    if relative.is_absolute() or ".." in relative.parts or "\\" in ref.uri or not relative.parts:
        raise RuntimeError(f"experiment spec URI is not a repository-relative path: {ref.uri!r}")
    relative_text = relative.as_posix()
    _git(repository_root, "ls-files", "--error-unmatch", "--", relative_text)
    committed = _git(repository_root, "show", f"HEAD:{relative_text}")
    local_path = repository_root.joinpath(*relative.parts)
    if not local_path.is_file():
        raise RuntimeError(f"committed experiment spec is absent locally: {ref.uri!r}")
    local = local_path.read_bytes()
    if local != committed:
        raise RuntimeError(f"experiment spec differs from HEAD: {ref.uri!r}")
    if ref.sha256 != sha256_bytes(local) or ref.size_bytes != len(local):
        raise RuntimeError(f"experiment spec identity moved: {ref.uri!r}")


def _load_verified_production_authority(
    *,
    bundle_path: Path,
    root_public_key_path: Path,
    expected_root_public_key_sha256: str,
    now: str | None = None,
) -> tuple[ProductionAuthorityBundle, str, Path, QualificationRegistry]:
    """Load only canonical, signed authority whose repository and registry still match."""
    try:
        expected_root = validate_expected_root_public_key_sha256(expected_root_public_key_sha256)
        payload = Path(bundle_path).read_bytes()
        bundle = validate_canonical_bytes(payload, ProductionAuthorityBundle)
        assert isinstance(bundle, ProductionAuthorityBundle)
        public_hex = Path(root_public_key_path).read_text(encoding="ascii").strip()
        if len(public_hex) != 64:
            raise ValueError("root public key must be exactly 32-byte Ed25519 hex")
        public_key = bytes.fromhex(public_hex)
        if sha256_bytes(public_key) != expected_root:
            raise ValueError(
                "external root public key does not match the externally supplied expected digest"
            )
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            bytes.fromhex(bundle.signature_hex), signing_payload(bundle)
        )
    except (OSError, ValueError, InvalidSignature, AssertionError) as exc:
        raise RuntimeError(f"production authority bundle verification failed: {exc}") from exc

    checked_at = now or _utc_now()
    validate_utc_timestamp(checked_at)
    if checked_at < bundle.issued_at or checked_at >= bundle.expires_at:
        raise RuntimeError("production authority bundle is not currently valid")
    registry = QualificationRegistry(Path(bundle.registry_root).resolve())
    try:
        trust_payload = registry.store.get_bytes(bundle.trust_policy)
        trust_policy = validate_canonical_bytes(trust_payload, QualificationTrustPolicy)
        assert isinstance(trust_policy, QualificationTrustPolicy)
        configured_ref = registry.configure_trust(trust_policy)
    except (OSError, ValueError, AssertionError, RuntimeError) as exc:
        raise RuntimeError(f"production authority trust policy is invalid: {exc}") from exc
    if configured_ref != bundle.trust_policy:
        raise RuntimeError("production authority trust-policy reference moved")
    for binding in bundle.trusted_heads:
        current = registry.current(binding.component)
        if (
            current is None
            or current.target_state in {QualificationState.SUSPENDED, QualificationState.RETIRED}
            or current.event_hash != binding.event_hash
            or current.record.sha256 != binding.record_sha256
        ):
            raise RuntimeError(
                f"production authority trusted head moved for {binding.component.name!r}"
            )

    repository_root = Path(bundle.repository_root).resolve()
    actual_root = Path(
        _git(repository_root, "rev-parse", "--show-toplevel").decode().strip()
    ).resolve()
    if actual_root != repository_root:
        raise RuntimeError("production authority repository root moved")
    actual_head = _git(repository_root, "rev-parse", "HEAD").decode().strip()
    if actual_head != bundle.repository_head:
        raise RuntimeError("production authority repository HEAD moved")
    verify_repository_clean(repository_root)
    for ref in bundle.allowed_experiment_specs:
        _verify_spec(repository_root, ref)
    request_payload = DEFAULT_REQUEST_PATH.read_bytes()
    if (
        bundle.admission_request.uri != DEFAULT_REQUEST_PATH.name
        or bundle.admission_request.sha256 != sha256_bytes(request_payload)
        or bundle.admission_request.size_bytes != len(request_payload)
    ):
        raise RuntimeError("fixed external admission request differs from the signed bundle")
    return bundle, sha256_bytes(payload), repository_root, registry


def load_verified_production_authority(
    *, expected_root_public_key_sha256: str
) -> tuple[ProductionAuthorityBundle, str, Path, QualificationRegistry]:
    """Load fixed external files under an independently supplied root identity."""
    return _load_verified_production_authority(
        bundle_path=DEFAULT_BUNDLE_PATH,
        root_public_key_path=DEFAULT_ROOT_KEY_PATH,
        expected_root_public_key_sha256=expected_root_public_key_sha256,
        now=None,
    )
