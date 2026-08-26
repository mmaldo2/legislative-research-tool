"""Add authoritative temporal and provenance fields to sponsorships.

Revision ID: 015_sponsorship_temporal
Revises: 014_add_person_party_spans
Create Date: 2026-08-20
"""

import sqlalchemy as sa
from alembic import op

revision = "015_sponsorship_temporal"
down_revision = "014_add_person_party_spans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "sponsorships_bill_id_person_id_classification_key",
        "sponsorships",
        type_="unique",
    )
    op.add_column(
        "sponsorships",
        sa.Column("episode", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("sponsorships", sa.Column("sponsorship_date", sa.Date(), nullable=True))
    op.add_column("sponsorships", sa.Column("sponsorship_withdrawn_date", sa.Date(), nullable=True))
    op.add_column("sponsorships", sa.Column("is_original_cosponsor", sa.Boolean(), nullable=True))
    op.add_column("sponsorships", sa.Column("source_name", sa.String(), nullable=True))
    op.add_column("sponsorships", sa.Column("source_url", sa.String(), nullable=True))
    op.add_column(
        "sponsorships",
        sa.Column("source_retrieved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_sponsorship_episode",
        "sponsorships",
        ["bill_id", "person_id", "classification", "episode"],
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM sponsorships
                WHERE episode <> 0
                   OR sponsorship_date IS NOT NULL
                   OR sponsorship_withdrawn_date IS NOT NULL
                   OR is_original_cosponsor IS NOT NULL
                   OR source_name IS NOT NULL
                   OR source_url IS NOT NULL
                   OR source_retrieved_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION
                    'cannot downgrade while sponsorship temporal or provenance facts exist';
            END IF;
        END $$;
        """
    )
    op.drop_constraint("uq_sponsorship_episode", "sponsorships", type_="unique")
    op.drop_column("sponsorships", "source_retrieved_at")
    op.drop_column("sponsorships", "source_url")
    op.drop_column("sponsorships", "source_name")
    op.drop_column("sponsorships", "is_original_cosponsor")
    op.drop_column("sponsorships", "sponsorship_withdrawn_date")
    op.drop_column("sponsorships", "sponsorship_date")
    op.drop_column("sponsorships", "episode")
    op.create_unique_constraint(
        "sponsorships_bill_id_person_id_classification_key",
        "sponsorships",
        ["bill_id", "person_id", "classification"],
    )
