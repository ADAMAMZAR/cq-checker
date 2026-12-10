"""Page of the linked file a chunk came from, when it differs from the chunk number

Revision ID: y5z6a7b8c9d0
Revises: x4y5z6a7b8c9
"""

from alembic import op
import sqlalchemy as sa

revision = "y5z6a7b8c9d0"
down_revision = "x4y5z6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_pages", sa.Column("source_page", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_pages", "source_page")
