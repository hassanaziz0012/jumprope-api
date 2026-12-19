"""drop unused sync_id columns on user_profile, conversation, conversation_message

Revision ID: e5a8b3c1d9f2
Revises: c41d9e7a2b60
Create Date: 2026-12-19 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5a8b3c1d9f2'
down_revision: Union[str, Sequence[str], None] = 'c41d9e7a2b60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ('user_profile', 'conversation', 'conversation_message')


def upgrade() -> None:
    for table in TABLES:
        op.drop_column(table, 'sync_id')


def downgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column('sync_id', sa.String(), nullable=True))
