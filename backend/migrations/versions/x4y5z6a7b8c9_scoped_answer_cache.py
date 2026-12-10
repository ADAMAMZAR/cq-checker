"""scope the answer cache and track the corpus version

Revision ID: x4y5z6a7b8c9
Revises: w3x4y5z6a7b8
Create Date: 2026-12-10

A cached answer is now tied to its scope (pipeline, models, regions, language, corpus version) and
keeps its own sources and layout. `corpus_state.version` is raised by triggers on every statement
that changes documents or pages, whoever runs it, which retires all older answers at once.

Rows written before this revision have no scope key, are never matched, and expire by TTL.
"""
from typing import Sequence, Union
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'x4y5z6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'w3x4y5z6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CORPUS_TABLES = ("documents", "document_pages", "page_clusters", "doc_groups")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE query_cache ADD COLUMN scope_key TEXT, ADD COLUMN query_norm TEXT, "
        "ADD COLUMN sources JSONB, ADD COLUMN layout VARCHAR(20)"
    )
    op.execute("CREATE INDEX ix_query_cache_scope_query ON query_cache (scope_key, query_norm)")
    op.execute(
        "CREATE TABLE corpus_state ("
        "singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton), version BIGINT NOT NULL DEFAULT 1)"
    )
    op.execute("INSERT INTO corpus_state DEFAULT VALUES")
    op.execute(
        "CREATE FUNCTION bump_corpus_version() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN UPDATE corpus_state SET version = version + 1; RETURN NULL; END $$"
    )
    for table in CORPUS_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_corpus_version AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE "
            f"ON {table} FOR EACH STATEMENT EXECUTE FUNCTION bump_corpus_version()"
        )


def downgrade() -> None:
    for table in CORPUS_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_corpus_version ON {table}")
    op.execute("DROP FUNCTION IF EXISTS bump_corpus_version()")
    op.execute("DROP TABLE IF EXISTS corpus_state")
    op.execute("DROP INDEX IF EXISTS ix_query_cache_scope_query")
    op.execute(
        "ALTER TABLE query_cache DROP COLUMN layout, DROP COLUMN sources, "
        "DROP COLUMN query_norm, DROP COLUMN scope_key"
    )
