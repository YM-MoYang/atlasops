"""Deduplicate content per tenant.

Revision ID: bfd9b3f6de5e
Revises: ca25e125ae7a
Create Date: 2026-12-21 12:06:11.640584
"""

from collections.abc import Sequence

from alembic import op

revision: str = "bfd9b3f6de5e"
down_revision: str | None = "ca25e125ae7a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    with op.batch_alter_table("document_revisions") as batch_op:
        batch_op.create_unique_constraint(
            "uq_document_revisions_tenant_checksum",
            ["tenant_id", "checksum"],
        )


def downgrade() -> None:
    """Revert this revision."""
    with op.batch_alter_table("document_revisions") as batch_op:
        batch_op.drop_constraint(
            "uq_document_revisions_tenant_checksum",
            type_="unique",
        )
