# U8B v3 source-census correction (append-only)

The complete-support reconstruction closes candidate construction but would be circular if
the archived source itself were incomplete. This final correction derives the fixed 117,
successor party, people, and vote-event canonical counts and row hashes directly from the
unchanged archive source and requires exact equality with the frozen pre-build database
snapshot before reconstructing support. It also replaces an order-sensitive reconstructed
source-byte check: the diagnosed mismatch was only PostgreSQL-versus-Python ordering of
mixed-case person IDs; row counts and content were equal.

The pre-118 failure census and total successor event/vote/member counts do not affect v3
candidate materialization and are inherited from the frozen pre-build DB record rather than
claimed as re-derived from the portable support source. Every materialization-relevant
fixed, party-fact, people, and vote-event count/hash is re-derived here.

Omission or substitution of any support-relevant source row is fatal. No artifact,
predicate, selection, outcome, provider call, or external cost changes.
