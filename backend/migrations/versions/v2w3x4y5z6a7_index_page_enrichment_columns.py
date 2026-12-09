"""index embedding_v2 and search_tsv

Revision ID: v2w3x4y5z6a7
Revises: u1v2w3x4y5z6
Create Date: 2026-12-09

search_tsv was created as a virtual generated column (the Postgres 18 default), and virtual
columns cannot be indexed. It is derived from search_text, so it is dropped and re-added as a
STORED generated column; nothing is lost.

Built after the backfill: every page has embedding_v2 and search_text. Nothing reads the
new columns yet, so these indexes only prepare the retrieval switch-over.
"""
from typing import Sequence, Union
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'v2w3x4y5z6a7'
down_revision: Union[str, Sequence[str], None] = 'u1v2w3x4y5z6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE document_pages DROP COLUMN search_tsv")
    op.execute(
        "ALTER TABLE document_pages ADD COLUMN search_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', coalesce(search_text, ''))) STORED NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_document_pages_embedding_v2_hnsw ON document_pages "
        "USING hnsw (embedding_v2 vector_cosine_ops)"
    )
    op.execute("CREATE INDEX ix_document_pages_search_tsv ON document_pages USING gin (search_tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_pages_search_tsv")
    op.execute("DROP INDEX IF EXISTS ix_document_pages_embedding_v2_hnsw")
    op.execute("ALTER TABLE document_pages DROP COLUMN search_tsv")
    op.execute(
        "ALTER TABLE document_pages ADD COLUMN search_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', coalesce(search_text, ''))) NOT NULL"
    )
