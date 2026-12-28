"""extend sales and inventory ledger for day 5

Revision ID: 54fd89789f90
Revises: 5d396fa1b978
Create Date: 2026-12-28 22:09:05.425615

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '54fd89789f90'
down_revision: Union[str, Sequence[str], None] = '5d396fa1b978'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- inventory_movements ---
    op.add_column(
        "inventory_movements",
        sa.Column("reference_type", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "inventory_movements",
        sa.Column("reference_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "inventory_movements",
        sa.Column("notes", sa.Text(), nullable=True),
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
    op.create_index(
        "ix_inventory_movements_reference",
        "inventory_movements",
        ["reference_type", "reference_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_movements_business_product_created",
        "inventory_movements",
        ["business_id", "product_id", "created_at"],
        unique=False,
    )

    # --- sales ---
    op.add_column(
        "sales",
        sa.Column("invoice_number", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "sales",
        sa.Column(
            "subtotal",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "sales",
        sa.Column(
            "discount",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "sales",
        sa.Column(
            "tax",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "sales",
        sa.Column(
            "total_amount",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "sales",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "sales",
        sa.Column("request_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "sales",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sales",
        sa.Column("cancel_reason", sa.Text(), nullable=True),
    )
    op.drop_constraint("ck_sales_status", "sales", type_="check")
    op.create_check_constraint(
        "ck_sales_status",
        "sales",
        "status IN ('completed', 'cancelled', 'voided', 'refunded')",
    )
    op.create_check_constraint(
        "ck_sales_subtotal_nonnegative",
        "sales",
        "subtotal >= 0",
    )
    op.create_check_constraint(
        "ck_sales_discount_nonnegative",
        "sales",
        "discount >= 0",
    )
    op.create_check_constraint(
        "ck_sales_discount_lte_subtotal",
        "sales",
        "discount <= subtotal",
    )
    op.create_check_constraint(
        "ck_sales_tax_nonnegative",
        "sales",
        "tax >= 0",
    )
    op.create_check_constraint(
        "ck_sales_total_amount_nonnegative",
        "sales",
        "total_amount >= 0",
    )
    op.create_check_constraint(
        "ck_sales_total_math",
        "sales",
        "total_amount = subtotal - discount + tax",
    )
    op.create_unique_constraint(
        "uq_sales_business_invoice_number",
        "sales",
        ["business_id", "invoice_number"],
    )
    op.create_unique_constraint(
        "uq_sales_business_idempotency_key",
        "sales",
        ["business_id", "idempotency_key"],
    )
    op.create_index(
        "ix_sales_business_sold_at",
        "sales",
        ["business_id", "sold_at"],
        unique=False,
    )

    # --- sale_items ---
    op.add_column(
        "sale_items",
        sa.Column(
            "line_total",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.create_check_constraint(
        "ck_sale_items_line_total_nonnegative",
        "sale_items",
        "line_total >= 0",
    )


def downgrade() -> None:
    """Downgrade schema."""
    # --- sale_items ---
    op.drop_constraint(
        "ck_sale_items_line_total_nonnegative",
        "sale_items",
        type_="check",
    )
    op.drop_column("sale_items", "line_total")

    # --- sales ---
    op.drop_index("ix_sales_business_sold_at", table_name="sales")
    op.drop_constraint("uq_sales_business_idempotency_key", "sales", type_="unique")
    op.drop_constraint("uq_sales_business_invoice_number", "sales", type_="unique")
    op.drop_constraint("ck_sales_total_math", "sales", type_="check")
    op.drop_constraint("ck_sales_total_amount_nonnegative", "sales", type_="check")
    op.drop_constraint("ck_sales_tax_nonnegative", "sales", type_="check")
    op.drop_constraint("ck_sales_discount_lte_subtotal", "sales", type_="check")
    op.drop_constraint("ck_sales_discount_nonnegative", "sales", type_="check")
    op.drop_constraint("ck_sales_subtotal_nonnegative", "sales", type_="check")
    op.drop_constraint("ck_sales_status", "sales", type_="check")
    op.create_check_constraint(
        "ck_sales_status",
        "sales",
        "status IN ('completed', 'voided', 'refunded')",
    )
    op.drop_column("sales", "cancel_reason")
    op.drop_column("sales", "cancelled_at")
    op.drop_column("sales", "request_hash")
    op.drop_column("sales", "idempotency_key")
    op.drop_column("sales", "total_amount")
    op.drop_column("sales", "tax")
    op.drop_column("sales", "discount")
    op.drop_column("sales", "subtotal")
    op.drop_column("sales", "invoice_number")

    # --- inventory_movements ---
    op.drop_index(
        "ix_inventory_movements_business_product_created",
        table_name="inventory_movements",
    )
    op.drop_index("ix_inventory_movements_reference", table_name="inventory_movements")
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
        "movement_type IN ('purchase', 'sale', 'adjustment', 'return')",
    )
    op.drop_column("inventory_movements", "notes")
    op.drop_column("inventory_movements", "reference_id")
    op.drop_column("inventory_movements", "reference_type")
