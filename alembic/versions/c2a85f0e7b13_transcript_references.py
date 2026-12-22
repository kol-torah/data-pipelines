"""transcript references: passages corrected by a person

Revision ID: c2a85f0e7b13
Revises: 9d41c7be2f60
Create Date: 2026-12-22 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c2a85f0e7b13'
down_revision: Union[str, Sequence[str], None] = '9d41c7be2f60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('transcript_references',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('audio_hash', sa.Text(), nullable=False),
    sa.Column('start_ms', sa.BigInteger(), nullable=False),
    sa.Column('end_ms', sa.BigInteger(), nullable=False),
    sa.Column('before', sa.Text(), nullable=False),
    sa.Column('after', sa.Text(), nullable=False),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('start_ms <= end_ms', name=op.f('ck_transcript_references_span')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_transcript_references_lesson_id_lessons')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_transcript_references'))
    )
    op.create_index(op.f('ix_transcript_references_lesson_id'), 'transcript_references', ['lesson_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema. Deletes what people corrected."""
    op.drop_index(op.f('ix_transcript_references_lesson_id'), table_name='transcript_references')
    op.drop_table('transcript_references')
