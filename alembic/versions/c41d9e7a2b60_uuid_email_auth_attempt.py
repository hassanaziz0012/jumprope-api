"""record uuids, unique lower(email), sync_id indexes, auth_attempt

Revision ID: c41d9e7a2b60
Revises: 7b2f4a91c3d5
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c41d9e7a2b60'
down_revision: Union[str, Sequence[str], None] = '7b2f4a91c3d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ('workout', 'goals', 'charts')
# Tables whose user_sync_token references user_profile.sync_token, with their ondelete rule
FK_TABLES = {'workout': None, 'goals': None, 'charts': None, 'rest_days': None, 'conversation': 'CASCADE'}


def _set_fk_update_cascade(enabled: bool) -> None:
    # Changing the password rotates sync_token, so child rows must follow the parent key.
    # Constraint names are the ones Postgres generated in the initial migration.
    for table, ondelete in FK_TABLES.items():
        name = f'{table}_user_sync_token_fkey'
        op.drop_constraint(name, table, type_='foreignkey')
        op.create_foreign_key(
            name, table, 'user_profile', ['user_sync_token'], ['sync_token'],
            onupdate='CASCADE' if enabled else None, ondelete=ondelete,
        )


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    # Fail early with a clear message rather than a bare unique violation.
    dupes = bind.execute(sa.text(
        "SELECT lower(email) FROM user_profile WHERE email IS NOT NULL "
        "GROUP BY lower(email) HAVING count(*) > 1"
    )).fetchall()
    if dupes:
        raise RuntimeError(
            "Cannot add unique index on lower(email): %d email(s) are used by more than one "
            "account (e.g. %s). Merge or fix those rows, then rerun the migration."
            % (len(dupes), dupes[0][0])
        )

    op.create_index('ix_user_profile_email_lower', 'user_profile', [sa.text('lower(email)')], unique=True)

    for table in TABLES:
        op.add_column(table, sa.Column('uuid', sa.String(), nullable=True))
        op.create_unique_constraint(f'uq_{table}_uuid', table, ['uuid'])
        op.create_index(f'ix_{table}_sync_id', table, ['sync_id'])

    _set_fk_update_cascade(True)

    op.create_table(
        'auth_attempt',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('key', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_auth_attempt_key', 'auth_attempt', ['key'])
    op.create_index('ix_auth_attempt_created_at', 'auth_attempt', ['created_at'])


def downgrade() -> None:
    """Downgrade schema."""
    _set_fk_update_cascade(False)
    op.drop_table('auth_attempt')
    for table in TABLES:
        op.drop_index(f'ix_{table}_sync_id', table_name=table)
        op.drop_constraint(f'uq_{table}_uuid', table, type_='unique')
        op.drop_column(table, 'uuid')
    op.drop_index('ix_user_profile_email_lower', table_name='user_profile')
