"""W8 修复：flow_node_instance 补 created_at/updated_at。

W2 时 ORM 声明了 TimestampMixin 但迁移未建对应列，插入时
报 UndefinedColumnError。历史发现：单测用的是 ORM 建表
（列齐全），真实 PG 库走迁移——两套 schema 漂移。本迁移对齐。

Revision ID: 0009_flow_timestamps
Revises: 0008_training
Create Date: 2026-10-06
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0009_flow_timestamps"
down_revision = "0008_training"
branch_labels = None
depends_on = None


def _cols() -> set[str]:
    insp = sa.inspect(op.get_bind())
    return {c["name"] for c in insp.get_columns("flow_node_instance")}


def upgrade() -> None:
    cols = _cols()
    if "created_at" not in cols:
        op.add_column(
            "flow_node_instance",
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
        )
    if "updated_at" not in cols:
        op.add_column(
            "flow_node_instance",
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now(), nullable=False),
        )


def downgrade() -> None:
    cols = _cols()
    if "updated_at" in cols:
        op.drop_column("flow_node_instance", "updated_at")
    if "created_at" in cols:
        op.drop_column("flow_node_instance", "created_at")
