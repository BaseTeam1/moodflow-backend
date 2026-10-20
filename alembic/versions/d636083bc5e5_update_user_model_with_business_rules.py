"""update user model with business rules

Revision ID: d636083bc5e5
Revises: 14882f7e3b6f
Create Date: 2026-09-28 11:40:34.883909

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd636083bc5e5'
down_revision: Union[str, Sequence[str], None] = '14882f7e3b6f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('users', sa.Column('birth_date', sa.Date(), nullable=True))
    op.add_column('users', sa.Column('parent_consent_confirmed', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('users', sa.Column('parent_email', sa.String(length=255), nullable=True))
    op.add_column('users', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'updated_at')
    op.drop_column('users', 'parent_email')
    op.drop_column('users', 'parent_consent_confirmed')
    op.drop_column('users', 'birth_date')
