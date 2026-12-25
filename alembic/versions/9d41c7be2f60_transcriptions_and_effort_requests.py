"""transcriptions, effort requests, and post-processing as a stage

Revision ID: 9d41c7be2f60
Revises: 1ac65c935d10
Create Date: 2026-12-22 12:00:00.000000

documents/plans/implemented/m1-transcripts-plan.md §5.6. Only additions: existing transcripts keep
their rows, with no transcription_id.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '9d41c7be2f60'
down_revision: Union[str, Sequence[str], None] = '1ac65c935d10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', type_='check')
    op.create_check_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', "stage IN ('diarize', 'transcribe', 'postprocess')")
    op.create_table('transcriptions',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('stage_run_id', sa.BigInteger(), nullable=False),
    sa.Column('diarization_id', sa.BigInteger(), nullable=False),
    sa.Column('whole_id', sa.BigInteger(), nullable=True),
    sa.Column('audio_hash', sa.Text(), nullable=False),
    sa.Column('config_name', sa.Text(), nullable=False),
    sa.Column('model_id', sa.Text(), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('effort', sa.BigInteger(), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('(effort = 1) = (whole_id IS NULL)', name=op.f('ck_transcriptions_whole_id')),
    sa.ForeignKeyConstraint(['diarization_id'], ['diarizations.id'], name=op.f('fk_transcriptions_diarization_id_diarizations')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_transcriptions_lesson_id_lessons')),
    sa.ForeignKeyConstraint(['stage_run_id'], ['stage_runs.id'], name=op.f('fk_transcriptions_stage_run_id_stage_runs')),
    sa.ForeignKeyConstraint(['whole_id'], ['transcriptions.id'], name=op.f('fk_transcriptions_whole_id_transcriptions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_transcriptions')),
    sa.UniqueConstraint('stage_run_id', name=op.f('uq_transcriptions_stage_run_id'))
    )
    op.create_index(op.f('ix_transcriptions_diarization_id'), 'transcriptions', ['diarization_id'], unique=False)
    op.create_index(op.f('ix_transcriptions_whole_id'), 'transcriptions', ['whole_id'], unique=False)
    op.create_index('ix_transcriptions_lesson_id_config_name', 'transcriptions', ['lesson_id', 'config_name'], unique=False)
    op.create_table('effort_requests',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lesson_id', sa.BigInteger(), nullable=False),
    sa.Column('stage', sa.Text(), nullable=False),
    sa.Column('base_run_id', sa.BigInteger(), nullable=False),
    sa.Column('effort', sa.BigInteger(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('start_ms', sa.BigInteger(), nullable=False),
    sa.Column('end_ms', sa.BigInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('done_run_id', sa.BigInteger(), nullable=True),
    sa.CheckConstraint('effort > 1', name=op.f('ck_effort_requests_effort')),
    sa.CheckConstraint("stage IN ('diarize', 'transcribe', 'postprocess')", name=op.f('ck_effort_requests_stage')),
    sa.ForeignKeyConstraint(['base_run_id'], ['stage_runs.id'], name=op.f('fk_effort_requests_base_run_id_stage_runs')),
    sa.ForeignKeyConstraint(['done_run_id'], ['stage_runs.id'], name=op.f('fk_effort_requests_done_run_id_stage_runs')),
    sa.ForeignKeyConstraint(['lesson_id'], ['lessons.id'], name=op.f('fk_effort_requests_lesson_id_lessons')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_effort_requests'))
    )
    op.create_index(op.f('ix_effort_requests_lesson_id'), 'effort_requests', ['lesson_id'], unique=False)
    op.create_index(op.f('ix_effort_requests_done_run_id'), 'effort_requests', ['done_run_id'], unique=False)
    op.create_index('uq_effort_requests_section', 'effort_requests', ['base_run_id', 'effort', 'kind', 'start_ms', 'end_ms'], unique=True)
    op.add_column('transcripts', sa.Column('transcription_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f('fk_transcripts_transcription_id_transcriptions'), 'transcripts', 'transcriptions', ['transcription_id'], ['id'])
    op.create_index(op.f('ix_transcripts_transcription_id'), 'transcripts', ['transcription_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema. Fails, changing nothing, once there are post-processing runs:
    the old constraint doesn't allow them, and their transcripts would lose their
    source."""
    op.drop_index(op.f('ix_transcripts_transcription_id'), table_name='transcripts')
    op.drop_constraint(op.f('fk_transcripts_transcription_id_transcriptions'), 'transcripts', type_='foreignkey')
    op.drop_column('transcripts', 'transcription_id')
    op.drop_table('effort_requests')
    op.drop_table('transcriptions')
    op.drop_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', type_='check')
    op.create_check_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', "stage IN ('diarize', 'transcribe')")
