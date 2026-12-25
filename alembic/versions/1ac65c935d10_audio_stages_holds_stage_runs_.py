"""audio stages: holds, stage runs, diarizations, transcripts

Revision ID: 1ac65c935d10
Revises: e67f66e8cfe4
Create Date: 2026-12-21 19:00:01.682813

documents/plans/implemented/m1-transcripts-plan.md §3: the tables of the audio stages 4–6.

The check constraints' value lists are frozen here, as in e67f66e8cfe4: a new reason,
stage or status is a new migration that replaces the constraint.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '1ac65c935d10'
down_revision: Union[str, Sequence[str], None] = 'e67f66e8cfe4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('lesson_holds',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolved_note', sa.Text(), nullable=True),
    sa.CheckConstraint("reason IN ('shared_audio', 'shared_url', 'short', 'wrong_recording', 'substitute_rabbi', 'not_qa', 'other')", name=op.f('ck_lesson_holds_reason')),
    sa.CheckConstraint("source IN ('auto', 'manual')", name=op.f('ck_lesson_holds_source')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_lesson_holds_lesson_id_lessons')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lesson_holds'))
    )
    op.create_index(op.f('ix_lesson_holds_lesson_id'), 'lesson_holds', ['lesson_id'], unique=False)
    op.create_index('uq_lesson_holds_open_lesson_reason', 'lesson_holds', ['lesson_id', 'reason'], unique=True, postgresql_where=sa.text('resolved_at IS NULL'))
    op.create_table('stage_runs',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('stage', sa.Text(), nullable=False),
    sa.Column('config_name', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('audio_duration_ms', sa.BigInteger(), nullable=True),
    sa.Column('git_sha', sa.Text(), nullable=False),
    sa.Column('git_dirty', sa.Boolean(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.CheckConstraint("stage IN ('diarize', 'transcribe')", name=op.f('ck_stage_runs_stage')),
    sa.CheckConstraint("status IN ('ok', 'failed')", name=op.f('ck_stage_runs_status')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_stage_runs_lesson_id_lessons')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_stage_runs'))
    )
    op.create_index('ix_stage_runs_lesson_id_stage', 'stage_runs', ['lesson_id', 'stage'], unique=False)
    op.create_table('diarizations',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('stage_run_id', sa.BigInteger(), nullable=False),
    sa.Column('audio_hash', sa.Text(), nullable=False),
    sa.Column('model_id', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_diarizations_lesson_id_lessons')),
    sa.ForeignKeyConstraint(['stage_run_id'], ['stage_runs.id'], name=op.f('fk_diarizations_stage_run_id_stage_runs')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_diarizations')),
    sa.UniqueConstraint('stage_run_id', name=op.f('uq_diarizations_stage_run_id'))
    )
    op.create_index(op.f('ix_diarizations_lesson_id'), 'diarizations', ['lesson_id'], unique=False)
    op.create_index('uq_diarizations_active_lesson_id', 'diarizations', ['lesson_id'], unique=True, postgresql_where=sa.text('is_active'))
    op.create_table('transcripts',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('stage_run_id', sa.BigInteger(), nullable=False),
    sa.Column('diarization_id', sa.BigInteger(), nullable=False),
    sa.Column('audio_hash', sa.Text(), nullable=False),
    sa.Column('config_name', sa.Text(), nullable=False),
    sa.Column('model_id', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('check_status', sa.Text(), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("check_status IN ('passed', 'flagged', 'failed')", name=op.f('ck_transcripts_check_status')),
    sa.ForeignKeyConstraint(['diarization_id'], ['diarizations.id'], name=op.f('fk_transcripts_diarization_id_diarizations')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_transcripts_lesson_id_lessons')),
    sa.ForeignKeyConstraint(['stage_run_id'], ['stage_runs.id'], name=op.f('fk_transcripts_stage_run_id_stage_runs')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_transcripts')),
    sa.UniqueConstraint('stage_run_id', name=op.f('uq_transcripts_stage_run_id'))
    )
    op.create_index(op.f('ix_transcripts_diarization_id'), 'transcripts', ['diarization_id'], unique=False)
    op.create_index('ix_transcripts_lesson_id_config_name', 'transcripts', ['lesson_id', 'config_name'], unique=False)
    op.create_index('uq_transcripts_active_lesson_id', 'transcripts', ['lesson_id'], unique=True, postgresql_where=sa.text('is_active'))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_transcripts_active_lesson_id', table_name='transcripts', postgresql_where=sa.text('is_active'))
    op.drop_index('ix_transcripts_lesson_id_config_name', table_name='transcripts')
    op.drop_index(op.f('ix_transcripts_diarization_id'), table_name='transcripts')
    op.drop_table('transcripts')
    op.drop_index('uq_diarizations_active_lesson_id', table_name='diarizations', postgresql_where=sa.text('is_active'))
    op.drop_index(op.f('ix_diarizations_lesson_id'), table_name='diarizations')
    op.drop_table('diarizations')
    op.drop_index('ix_stage_runs_lesson_id_stage', table_name='stage_runs')
    op.drop_table('stage_runs')
    op.drop_index('uq_lesson_holds_open_lesson_reason', table_name='lesson_holds', postgresql_where=sa.text('resolved_at IS NULL'))
    op.drop_index(op.f('ix_lesson_holds_lesson_id'), table_name='lesson_holds')
    op.drop_table('lesson_holds')
