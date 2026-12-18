"""make rest day dates unique per user

Revision ID: 7b2f4a91c3d5
Revises: dda6c3f8d77e
Create Date: 2026-12-18 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '7b2f4a91c3d5'
down_revision: Union[str, Sequence[str], None] = 'dda6c3f8d77e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # The name Postgres gave the unnamed constraint in the initial migration
    op.drop_constraint('rest_days_date_key', 'rest_days', type_='unique')
    op.create_unique_constraint('uq_rest_days_user_sync_token_date', 'rest_days', ['user_sync_token', 'date'])


def downgrade() -> None:
    """Downgrade schema."""
    # Fails if two users have since rested on the same date
    op.drop_constraint('uq_rest_days_user_sync_token_date', 'rest_days', type_='unique')
    op.create_unique_constraint('rest_days_date_key', 'rest_days', ['date'])
