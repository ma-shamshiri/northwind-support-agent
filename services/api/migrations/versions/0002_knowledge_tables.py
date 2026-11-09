"""Knowledge tables: documents, chunks and embeddings (northwind_knowledge.models).

The `vector` extension these tables need was enabled by revision 0001. The
`embedding` column has no fixed dimension, so embeddings of several models or
dimensions can be stored and compared side by side; see the models module.

Revision ID: 0002
Revises: 0001
Created: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kb_documents",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("superseded_by", sa.Text(), nullable=True),
        sa.Column("applies_to", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("last_reviewed", sa.Date(), nullable=False),
        sa.Column("source_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('current', 'superseded')", name=op.f("ck_kb_documents_status_valid")
        ),
        sa.CheckConstraint(
            "octet_length(source_hash) = 32", name=op.f("ck_kb_documents_source_hash_is_sha256")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_documents")),
    )
    op.create_table(
        "kb_embeddings",
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("input_hash", sa.LargeBinary(), nullable=False),
        sa.Column("embedding", VECTOR(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("dimensions > 0", name=op.f("ck_kb_embeddings_dimensions_positive")),
        sa.CheckConstraint(
            "octet_length(input_hash) = 32", name=op.f("ck_kb_embeddings_input_hash_is_sha256")
        ),
        sa.CheckConstraint(
            "vector_dims(embedding) = dimensions",
            name=op.f("ck_kb_embeddings_embedding_has_dimensions"),
        ),
        sa.PrimaryKeyConstraint("model", "dimensions", "input_hash", name=op.f("pk_kb_embeddings")),
    )
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("section_path", sa.Text(), nullable=False),
        sa.Column("section_slugs", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embed_input", sa.Text(), nullable=False),
        sa.Column("input_hash", sa.LargeBinary(), nullable=False),
        sa.Column("identifiers", sa.Text(), nullable=False),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                # A copy of models.SEARCH_VECTOR: a migration must not change when
                # application code does.
                "setweight(to_tsvector('english'::regconfig, section_path), 'A')"
                " || to_tsvector('english'::regconfig, text)"
                " || setweight(to_tsvector('simple'::regconfig, identifiers), 'A')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint("text <> ''", name=op.f("ck_kb_chunks_text_not_empty")),
        sa.CheckConstraint(
            "octet_length(input_hash) = 32", name=op.f("ck_kb_chunks_input_hash_is_sha256")
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["kb_documents.id"],
            name=op.f("fk_kb_chunks_document_id_kb_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_chunks")),
        sa.UniqueConstraint(
            "profile",
            "document_id",
            "ordinal",
            name=op.f("uq_kb_chunks_profile_document_id_ordinal"),
        ),
    )
    op.create_index(op.f("ix_kb_chunks_input_hash"), "kb_chunks", ["input_hash"], unique=False)
    op.create_index(
        op.f("ix_kb_chunks_search_vector"),
        "kb_chunks",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_kb_chunks_search_vector"), table_name="kb_chunks", postgresql_using="gin"
    )
    op.drop_index(op.f("ix_kb_chunks_input_hash"), table_name="kb_chunks")
    op.drop_table("kb_chunks")
    op.drop_table("kb_embeddings")
    op.drop_table("kb_documents")
