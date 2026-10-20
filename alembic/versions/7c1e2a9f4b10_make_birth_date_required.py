"""make birth_date required

Revision ID: 7c1e2a9f4b10
Revises: d636083bc5e5
Create Date: 2026-10-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7c1e2a9f4b10'
down_revision: Union[str, Sequence[str], None] = 'd636083bc5e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column('users', 'birth_date', existing_type=sa.Date(), nullable=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column('users', 'birth_date', existing_type=sa.Date(), nullable=True)
