"""Add issues.prediction_id linking a stored issue to its ML prediction.

Revision ID: 013
Revises: 012
Create Date: 2026-12-06

The vision model writes one ``predictions`` document per inference to MongoDB
for drift detection, but that document had no id an Issue row could point at
and no human label. Admin review now writes ``actual_label`` back through this
shared id, giving the drift flow a real ground-truth accuracy signal.

Nullable deliberately: rows created before this migration, and reports with no
vision prediction, simply carry no link.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "013"
down_revision: Union[str, None] = "012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # batch_alter_table keeps this portable to SQLite (the test suite runs the
    # migrations against an in-memory SQLite database).
    with op.batch_alter_table("issues", schema=None) as batch_op:
        batch_op.add_column(sa.Column("prediction_id", sa.String(length=64), nullable=True))
        batch_op.create_index(batch_op.f("ix_issues_prediction_id"), ["prediction_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("issues", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_issues_prediction_id"))
        batch_op.drop_column("prediction_id")
