"""move the schema the app used to create at startup into a migration

Revision ID: w3x4y5z6a7b8
Revises: v2w3x4y5z6a7
Create Date: 2026-12-10

`app/db/init_db.py` ran this DDL on every cold start. Every statement is guarded, so it is a
no-op on databases that already have these objects (production does) and fills them in on a
database built from migrations alone, which was missing the folders table and two columns.
"""
from typing import Sequence, Union
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'w3x4y5z6a7b8'
down_revision: Union[str, Sequence[str], None] = 'v2w3x4y5z6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS document_folders ("
        "id UUID PRIMARY KEY, name VARCHAR(255) NOT NULL UNIQUE, "
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW())"
    )
    op.execute(
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS folder_id UUID "
        "REFERENCES document_folders(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS region VARCHAR(20) NOT NULL DEFAULT 'GENERAL'")
    op.execute(
        "INSERT INTO document_folders (id, name) SELECT gen_random_uuid(), 'General' "
        "WHERE NOT EXISTS (SELECT 1 FROM document_folders)"
    )
    op.execute("ALTER TABLE features ALTER COLUMN route_path TYPE TEXT")


def downgrade() -> None:
    """Left in place: these objects usually predate this revision and hold data."""
