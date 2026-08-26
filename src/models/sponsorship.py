from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database import Base


# NOTE: autoresearch/prepare.py has hardcoded SQL referencing these columns.
# Update that file if you rename or remove columns here.
class Sponsorship(Base):
    __tablename__ = "sponsorships"
    __table_args__ = (
        UniqueConstraint(
            "bill_id",
            "person_id",
            "classification",
            "episode",
            name="uq_sponsorship_episode",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bill_id: Mapped[str] = mapped_column(ForeignKey("bills.id"), nullable=False, index=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String, nullable=False)
    episode: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    sponsorship_date: Mapped[date | None] = mapped_column(Date)
    sponsorship_withdrawn_date: Mapped[date | None] = mapped_column(Date)
    is_original_cosponsor: Mapped[bool | None] = mapped_column(Boolean)
    source_name: Mapped[str | None] = mapped_column(String)
    source_url: Mapped[str | None] = mapped_column(String)
    source_retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    bill: Mapped["Bill"] = relationship(back_populates="sponsorships")
    person: Mapped["Person"] = relationship(back_populates="sponsorships")


def latest_sponsorship_episodes(sponsorships: Iterable[Sponsorship]) -> list[Sponsorship]:
    """Return one current-facing row per person and classification.

    Temporal history may contain multiple episodes when a cosponsor withdraws and later rejoins.
    Existing product surfaces are entity-level, so they should expose the latest episode while
    dedicated history fields retain every episode.
    """
    selected: dict[tuple[str, str], Sponsorship] = {}
    for sponsorship in sponsorships:
        key = (sponsorship.person_id, sponsorship.classification)
        previous = selected.get(key)
        if previous is None or sponsorship.episode > previous.episode:
            selected[key] = sponsorship
    return sorted(
        selected.values(),
        key=lambda row: (row.classification, row.person_id, row.episode),
    )
