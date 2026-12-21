"""Add parent/child chunk kind.

Revision ID: 5bf6d13fda4a
Revises: bfd9b3f6de5e
Create Date: 2026-12-21 12:17:51.964910
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5bf6d13fda4a"
down_revision: str | None = "bfd9b3f6de5e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    with op.batch_alter_table("document_chunks") as batch_op:
        batch_op.add_column(
            sa.Column(
                "chunk_kind",
                sa.String(length=16),
                server_default="child",
                nullable=False,
            )
        )
        batch_op.create_check_constraint(
            "chunk_kind_is_valid",
            "chunk_kind IN ('parent', 'child')",
        )


def downgrade() -> None:
    """Revert this revision."""
    with op.batch_alter_table("document_chunks") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_document_chunks_chunk_kind_is_valid"),
            type_="check",
        )
        batch_op.drop_column("chunk_kind")
