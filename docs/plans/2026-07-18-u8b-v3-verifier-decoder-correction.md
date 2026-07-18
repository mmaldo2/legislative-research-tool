# U8B v3 verifier decoder correction (append-only)

The single permitted v3 build produced an immutable archive and finalized record. The
first independent verification stopped before inspecting scientific predicates because
the verifier decoded JSON with `json.loads` and then called a strict Pydantic constructor.
JSON arrays therefore remained Python lists and were rejected for five tuple-typed fields.

This correction binds the exact existing archive and finalized-record bytes. It changes
only support-row decoding to Pydantic JSON mode. It does not rebuild or alter the archive,
selection, exposure index, candidate predicates, model outcomes, or external cost. The
correction itself must be committed before the verifier is rerun.
