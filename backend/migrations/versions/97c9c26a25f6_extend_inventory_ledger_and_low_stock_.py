"""extend inventory ledger and low stock threshold for day 6

Revision ID: 97c9c26a25f6
Revises: 54fd89789f90
Create Date: 2026-12-28 22:30:43.376433

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '97c9c26a25f6'
down_revision: Union[str, Sequence[str], None] = '54fd89789f90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- products ---
    op.add_column(
        "products",
        sa.Column("low_stock_threshold", sa.Numeric(precision=12, scale=2), nullable=True),
    )
    op.create_check_constraint(
        "ck_products_low_stock_threshold_nonnegative",
        "products",
        "low_stock_threshold IS NULL OR low_stock_threshold >= 0",
    )

    # --- inventory_movements ---
    op.add_column(
        "inventory_movements",
        sa.Column("created_by", sa.UUID(), nullable=True),
    )
    op.add_column(
        "inventory_movements",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "inventory_movements",
        sa.Column("request_hash", sa.String(length=64), nullable=True),
    )

    op.drop_constraint(
        "ck_inventory_movement_quantity_sign",
        "inventory_movements",
        type_="check",
    )
    op.drop_constraint(
        "ck_inventory_movement_type",
        "inventory_movements",
        type_="check",
    )
    op.create_check_constraint(
        "ck_inventory_movement_type",
        "inventory_movements",
        "movement_type IN ("
        "'opening_stock', 'purchase', 'stock_in', 'sale', 'return', "
        "'sale_return', 'damage', 'loss', 'adjustment', 'adjustment_in', 'adjustment_out'"
        ")",
    )
    op.create_check_constraint(
        "ck_inventory_movement_quantity_sign",
        "inventory_movements",
        "(movement_type IN ('opening_stock', 'purchase', 'stock_in', 'return', 'sale_return', 'adjustment_in') AND quantity > 0) "
        "OR (movement_type IN ('sale', 'damage', 'loss', 'adjustment_out') AND quantity < 0) "
        "OR (movement_type = 'adjustment' AND quantity <> 0)",
    )

    op.create_index(
        "ix_inventory_movements_business_type_created",
        "inventory_movements",
        ["business_id", "movement_type", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_movements_created_by",
        "inventory_movements",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        "uq_opening_stock_per_store_product",
        "inventory_movements",
        ["business_id", "store_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("movement_type = 'opening_stock'"),
    )
    op.create_unique_constraint(
        "uq_inventory_movements_business_idempotency_key",
        "inventory_movements",
        ["business_id", "idempotency_key"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    # --- inventory_movements ---
    op.drop_constraint(
        "uq_inventory_movements_business_idempotency_key",
        "inventory_movements",
        type_="unique",
    )
    op.drop_index(
        "uq_opening_stock_per_store_product",
        table_name="inventory_movements",
        postgresql_where=sa.text("movement_type = 'opening_stock'"),
    )
    op.drop_index("ix_inventory_movements_created_by", table_name="inventory_movements")
    op.drop_index(
        "ix_inventory_movements_business_type_created",
        table_name="inventory_movements",
    )

    op.drop_constraint(
        "ck_inventory_movement_quantity_sign",
        "inventory_movements",
        type_="check",
    )
    op.drop_constraint(
        "ck_inventory_movement_type",
        "inventory_movements",
        type_="check",
    )
    op.create_check_constraint(
        "ck_inventory_movement_type",
        "inventory_movements",
        "movement_type IN ('opening_stock', 'sale', 'purchase', 'return', 'damage', 'adjustment')",
    )
    op.create_check_constraint(
        "ck_inventory_movement_quantity_sign",
        "inventory_movements",
        "(movement_type IN ('opening_stock', 'purchase', 'return') AND quantity > 0) "
        "OR (movement_type IN ('sale', 'damage') AND quantity < 0) "
        "OR (movement_type = 'adjustment' AND quantity <> 0)",
    )

    op.drop_column("inventory_movements", "request_hash")
    op.drop_column("inventory_movements", "idempotency_key")
    op.drop_column("inventory_movements", "created_by")

    # --- products ---
    op.drop_constraint(
        "ck_products_low_stock_threshold_nonnegative",
        "products",
        type_="check",
    )
    op.drop_column("products", "low_stock_threshold")
