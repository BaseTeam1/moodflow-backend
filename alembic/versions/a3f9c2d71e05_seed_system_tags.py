"""seed system tags

Revision ID: a3f9c2d71e05
Revises: e51851f3002c
Create Date: 2026-10-20 22:15:00.000000

"""
import uuid
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3f9c2d71e05'
down_revision: Union[str, Sequence[str], None] = 'e51851f3002c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Fixed ids so system tags are the same in every environment.
SYSTEM_TAGS = {
    '99f6e40a-eb40-4a6f-b908-a369beafbf3c': 'Навчання',
    '865d725e-a489-41b4-84ea-ea3267bca644': 'Робота',
    '9aa9eb30-ba0a-4189-83c9-02d393705751': 'Сон',
    'cb3286e2-ed2f-4122-9882-6ad4f6fc124a': 'Спілкування',
    'e6aa7916-07be-4204-bae6-f2f52424197a': 'Відпочинок',
    '0a1c8a40-bf19-4897-a828-d04b8d3adb4a': 'Фізична активність',
}

tags = sa.table(
    'tags',
    sa.column('id', sa.UUID()),
    sa.column('name', sa.String()),
    sa.column('category', sa.String()),
    sa.column('user_id', sa.UUID()),
    sa.column('created_at', sa.DateTime(timezone=True)),
    sa.column('updated_at', sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    """Upgrade schema."""
    now = datetime.now(UTC)
    op.bulk_insert(tags, [
        {'id': uuid.UUID(tag_id), 'name': name, 'category': None, 'user_id': None,
         'created_at': now, 'updated_at': now}
        for tag_id, name in SYSTEM_TAGS.items()
    ])


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(tags.delete().where(tags.c.id.in_([uuid.UUID(t) for t in SYSTEM_TAGS])))
