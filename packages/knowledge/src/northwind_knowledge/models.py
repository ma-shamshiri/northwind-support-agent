"""Knowledge tables, as SQLAlchemy ORM models.

The tables live in the API's database, because the agent runs inside the API
service. They are created by the API's Alembic chain
(`services/api/migrations/versions/0002_knowledge_tables.py`), whose `env.py`
includes this metadata, so `alembic check` covers both. This package imports
nothing from the API, so there is no import cycle.

The naming convention repeats the API's (northwind_api.models) so constraint names
follow one pattern in the shared database.

Embeddings are content-addressed: an embedding is a pure function of the exact
input text, the model and the dimensions, so `kb_embeddings` is keyed by exactly
those. Chunks point at their embeddings through `input_hash`. This has three
consequences:

- unchanged text is never embedded twice, even when its chunk row is rebuilt
- several models or dimensions live side by side in one table, as separate rows,
  and a search filters on one (model, dimensions) pair, so vectors from different
  models can never be compared with each other
- the `embedding` column has no fixed dimension (`vector`, not `vector(1536)`);
  a CHECK constraint ties each row's length to its `dimensions` column. An
  approximate index, if ever needed, would be a partial expression index per
  model: `((embedding::vector(1536)) vector_cosine_ops) WHERE model = ...`.
"""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# The full-text representation of a chunk. The section path starts with the
# document title, so title and headings carry the most weight. Identifiers (model
# numbers, error codes) are added in compact form through the `simple`
# configuration, which keeps each one a single word, with the same top weight: an
# exact model number or error code is the strongest keyword signal there is. See
# identifiers.py.
SEARCH_VECTOR = (
    "setweight(to_tsvector('english'::regconfig, section_path), 'A')"
    " || to_tsvector('english'::regconfig, text)"
    " || setweight(to_tsvector('simple'::regconfig, identifiers), 'A')"
)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class KbDocument(Base):
    """One source document. Upserted from `knowledge_base/` on every ingestion run."""

    __tablename__ = "kb_documents"
    __table_args__ = (
        CheckConstraint("status IN ('current', 'superseded')", name="status_valid"),
        CheckConstraint("octet_length(source_hash) = 32", name="source_hash_is_sha256"),
    )

    # The file stem, for example `nw-g5-error-codes`.
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # No foreign key: a self-reference would force an insert order within a run, and
    # the loader already checks that the target exists and is current.
    superseded_by: Mapped[str | None] = mapped_column(Text)
    applies_to: Mapped[list[str]] = mapped_column(ARRAY(Text))
    last_reviewed: Mapped[date] = mapped_column(Date)
    source_hash: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KbChunk(Base):
    """A retrievable piece of a document under one chunking profile."""

    __tablename__ = "kb_chunks"
    __table_args__ = (
        UniqueConstraint("profile", "document_id", "ordinal"),
        CheckConstraint("octet_length(input_hash) = 32", name="input_hash_is_sha256"),
        CheckConstraint("text <> ''", name="text_not_empty"),
        Index(None, "search_vector", postgresql_using="gin"),
        Index(None, "input_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[str] = mapped_column(ForeignKey("kb_documents.id", ondelete="CASCADE"))
    # Chunking profile name, for example `sections-2000-ctx` (see chunking.py).
    profile: Mapped[str] = mapped_column(Text)
    ordinal: Mapped[int] = mapped_column(Integer)
    # Heading of the chunk's own section, for display and citations.
    section: Mapped[str] = mapped_column(Text)
    # Title and headings down to the chunk: "NW-G5 error codes > E-104: ...".
    section_path: Mapped[str] = mapped_column(Text)
    # Slugs of every section the chunk covers, used to match evaluation labels.
    section_slugs: Mapped[list[str]] = mapped_column(ARRAY(Text))
    # The original text, for display and citations.
    text: Mapped[str] = mapped_column(Text)
    # What is sent to the embedding model: text, optionally with a context header.
    embed_input: Mapped[str] = mapped_column(Text)
    input_hash: Mapped[bytes] = mapped_column(LargeBinary)
    identifiers: Mapped[str] = mapped_column(Text)
    search_vector: Mapped[str] = mapped_column(TSVECTOR, Computed(SEARCH_VECTOR, persisted=True))


class KbEmbedding(Base):
    __tablename__ = "kb_embeddings"
    __table_args__ = (
        PrimaryKeyConstraint("model", "dimensions", "input_hash"),
        CheckConstraint("dimensions > 0", name="dimensions_positive"),
        CheckConstraint("vector_dims(embedding) = dimensions", name="embedding_has_dimensions"),
        CheckConstraint("octet_length(input_hash) = 32", name="input_hash_is_sha256"),
    )

    model: Mapped[str] = mapped_column(Text)
    dimensions: Mapped[int] = mapped_column(Integer)
    input_hash: Mapped[bytes] = mapped_column(LargeBinary)
    embedding: Mapped[list[float]] = mapped_column(VECTOR())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
