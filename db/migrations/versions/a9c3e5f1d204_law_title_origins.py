"""law_title_origins: whether a law's long title is its bill's original title (ADR-0045)

Revision ID: a9c3e5f1d204
Revises: f2b8d61c4e07
Create Date: 2026-12-09 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a9c3e5f1d204'
down_revision: Union[str, None] = 'f2b8d61c4e07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'law_title_origins',
        sa.Column('law_identifier', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('bill', sa.Text(), nullable=True),
        sa.Column('package', sa.Text(), nullable=True),
        sa.Column('version', sa.Text(), nullable=True),
        sa.Column('introduced_title', sa.Text(), nullable=True),
        sa.Column('enacted_title', sa.Text(), nullable=True),
        sa.Column('introduced_words', sa.Integer(), nullable=True),
        sa.Column('enacted_words', sa.Integer(), nullable=True),
        sa.Column('kept_share', sa.Float(), nullable=True),
        sa.Column('original_share', sa.Float(), nullable=True),
        sa.Column('located_in', sa.JSON(), nullable=False, server_default='[]'),
        sa.Column('content_hash', sa.Text(), nullable=False),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('law_identifier'),
    )


def downgrade() -> None:
    op.drop_table('law_title_origins')
