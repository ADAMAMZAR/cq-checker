"""region arrays, doc groups and page enrichment columns

Revision ID: u1v2w3x4y5z6
Revises: t0u1v2w3x4y5
Create Date: 2026-12-09

Additive only. Nothing in the running application reads these columns yet, and the
old `documents.region` and `document_pages.embedding` are left as they are:

  * `doc_groups` and `page_clusters`: link the regional versions of one document,
    and pages that say the same thing across regions.
  * `documents`: doc_group_id, regions[], language, doc_type, version,
    effective_date, status.
  * `document_pages`: section map, English summary and keywords, search_text with a
    generated `simple` tsvector, and a second embedding (`embedding_v2`).

The HNSW index on `embedding_v2` and the GIN index on `search_tsv` are created after
the backfill, in a later migration.
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, UUID

# revision identifiers, used by Alembic.
revision: str = 'u1v2w3x4y5z6'
down_revision: Union[str, Sequence[str], None] = 't0u1v2w3x4y5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "doc_groups",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(255), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_table(
        "page_clusters",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("doc_group_id", UUID(as_uuid=True), sa.ForeignKey("doc_groups.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_page_clusters_doc_group_id", "page_clusters", ["doc_group_id"])

    op.add_column("documents", sa.Column(
        "doc_group_id", UUID(as_uuid=True), sa.ForeignKey("doc_groups.id", ondelete="SET NULL"), nullable=True))
    op.add_column("documents", sa.Column("regions", ARRAY(sa.Text()), nullable=True))
    op.add_column("documents", sa.Column("language", sa.String(10), nullable=True))
    op.add_column("documents", sa.Column("doc_type", sa.String(20), nullable=True))
    op.add_column("documents", sa.Column("version", sa.String(50), nullable=True))
    op.add_column("documents", sa.Column("effective_date", sa.Date(), nullable=True))
    op.add_column("documents", sa.Column("status", sa.String(20), nullable=False, server_default="active"))
    op.create_index("ix_documents_doc_group_id", "documents", ["doc_group_id"])
    op.create_index("ix_documents_regions", "documents", ["regions"], postgresql_using="gin")

    op.add_column("document_pages", sa.Column("section_id", sa.Integer(), nullable=True))
    op.add_column("document_pages", sa.Column("section_title", sa.Text(), nullable=True))
    op.add_column("document_pages", sa.Column("continues_prev", sa.Boolean(), nullable=True))
    op.add_column("document_pages", sa.Column("summary_en", sa.Text(), nullable=True))
    op.add_column("document_pages", sa.Column("keywords_en", ARRAY(sa.Text()), nullable=True))
    op.add_column("document_pages", sa.Column("search_text", sa.Text(), nullable=True))
    op.add_column("document_pages", sa.Column(
        "search_tsv", TSVECTOR, sa.Computed("to_tsvector('simple', coalesce(search_text, ''))", persisted=True), nullable=False))
    op.add_column("document_pages", sa.Column("token_count", sa.Integer(), nullable=True))
    op.add_column("document_pages", sa.Column("enriched_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("document_pages", sa.Column("embedding_v2", Vector(1536), nullable=True))
    op.add_column("document_pages", sa.Column(
        "cluster_id", UUID(as_uuid=True), sa.ForeignKey("page_clusters.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_document_pages_cluster_id", "document_pages", ["cluster_id"])


def downgrade() -> None:
    op.drop_index("ix_document_pages_cluster_id", table_name="document_pages")
    for column in ("cluster_id", "embedding_v2", "enriched_at", "token_count", "search_tsv", "search_text",
                   "keywords_en", "summary_en", "continues_prev", "section_title", "section_id"):
        op.drop_column("document_pages", column)
    op.drop_index("ix_documents_regions", table_name="documents")
    op.drop_index("ix_documents_doc_group_id", table_name="documents")
    for column in ("status", "effective_date", "version", "doc_type", "language", "regions", "doc_group_id"):
        op.drop_column("documents", column)
    op.drop_index("ix_page_clusters_doc_group_id", table_name="page_clusters")
    op.drop_table("page_clusters")
    op.drop_table("doc_groups")
