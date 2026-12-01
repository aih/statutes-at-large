"""pending_laws.forms: the forms GovInfo has a pending law in (ADR-0043)

Revision ID: f2b8d61c4e07
Revises: c5d0e7a3f218
Create Date: 2026-12-01 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f2b8d61c4e07'
down_revision: Union[str, None] = 'c5d0e7a3f218'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('pending_laws', sa.Column('forms', sa.JSON(), nullable=False, server_default='[]'))


def downgrade() -> None:
    op.drop_column('pending_laws', 'forms')
