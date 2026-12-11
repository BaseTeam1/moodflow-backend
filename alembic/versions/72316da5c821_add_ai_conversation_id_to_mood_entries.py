"""add ai_conversation_id to mood entries (AI drafts, BR3)

Revision ID: 72316da5c821
Revises: c4d2e8f1a7b3
Create Date: 2026-12-11 14:18:08.987197

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '72316da5c821'
down_revision: Union[str, Sequence[str], None] = 'c4d2e8f1a7b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('mood_entries', sa.Column('ai_conversation_id', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_mood_entries_ai_conversation_id'), 'mood_entries', ['ai_conversation_id'], unique=False)
    op.create_foreign_key('fk_mood_entries_ai_conversation_id', 'mood_entries', 'ai_conversations', ['ai_conversation_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('fk_mood_entries_ai_conversation_id', 'mood_entries', type_='foreignkey')
    op.drop_index(op.f('ix_mood_entries_ai_conversation_id'), table_name='mood_entries')
    op.drop_column('mood_entries', 'ai_conversation_id')
