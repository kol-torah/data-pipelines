"""Two transcriptions of every lesson instead of a retry loop; the old lab and other
unused tables go

Revision ID: 5b0e93d1c7a4
Revises: c2a85f0e7b13
Create Date: 2026-12-25 09:00:00.000000

documents/pipelines/audio.md. `transcripts` was made from `transcriptions` and
`effort_requests` never had an answered request. `lesson_duplicates` was never used.
`transcript_references` held passages corrected by hand: the migration stops if there are
any. The columns dropped from `diarizations` and `transcriptions` are also inside `result`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '5b0e93d1c7a4'
down_revision: Union[str, Sequence[str], None] = 'c2a85f0e7b13'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    for table, why in (
        ("transcript_references", "passages corrected by hand"),
        ("lesson_duplicates", "duplicates someone decided on"),
        ("transcriptions WHERE effort > 1", "transcriptions of single sections"),
    ):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {table}")):
            raise RuntimeError(f"there are {why}; this migration would delete them")

    op.drop_table('transcripts')
    op.drop_table('effort_requests')
    op.drop_table('transcript_references')
    op.drop_table('lesson_duplicates')
    op.execute("DROP TABLE lab.lab_jobs")
    op.execute("DROP SCHEMA lab")

    op.drop_constraint(op.f('ck_transcriptions_whole_id'), 'transcriptions', type_='check')
    op.drop_index(op.f('ix_transcriptions_whole_id'), table_name='transcriptions')
    for column in ('whole_id', 'effort', 'model_id', 'params'):
        op.drop_column('transcriptions', column)
    for column in ('model_id', 'params'):
        op.drop_column('diarizations', column)

    # Attempts whose only result was a transcript.
    op.execute(
        "DELETE FROM stage_runs r WHERE stage = 'postprocess' OR (stage = 'transcribe' AND status = 'ok'"
        " AND NOT EXISTS (SELECT 1 FROM transcriptions t WHERE t.stage_run_id = r.id))"
    )
    op.drop_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', type_='check')
    op.create_check_constraint(op.f('ck_stage_runs_stage'), 'stage_runs', "stage IN ('diarize', 'transcribe')")


def downgrade() -> None:
    """The rows are gone: restore a dump made before the upgrade instead."""
    raise NotImplementedError("restore a dump made before this migration")
