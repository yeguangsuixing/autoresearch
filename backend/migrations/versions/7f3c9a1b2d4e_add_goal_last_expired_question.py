"""add goal last_expired_question

Revision ID: 7f3c9a1b2d4e
Revises: 269cf372ef87
Create Date: 2026-12-26 19:20:00.000000
"""
import sqlalchemy as sa
from alembic import op

revision = '7f3c9a1b2d4e'
down_revision = '269cf372ef87'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('goals', schema=None) as batch_op:
        batch_op.add_column(sa.Column('last_expired_question', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('goals', schema=None) as batch_op:
        batch_op.drop_column('last_expired_question')
