"""per-stage timings and routing trace on chat_logs

Revision ID: t0u1v2w3x4y5
Revises: s9t0u1v2w3x4
Create Date: 2026-12-09

Adds three nullable columns to `chat_logs`: ttft_ms, stage_ms and trace.
Existing rows keep NULL in all three.
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision: str = 't0u1v2w3x4y5'
down_revision: Union[str, Sequence[str], None] = 's9t0u1v2w3x4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_logs", sa.Column("ttft_ms", sa.Integer(), nullable=True))
    op.add_column("chat_logs", sa.Column("stage_ms", JSONB(), nullable=True))
    op.add_column("chat_logs", sa.Column("trace", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_logs", "trace")
    op.drop_column("chat_logs", "stage_ms")
    op.drop_column("chat_logs", "ttft_ms")
