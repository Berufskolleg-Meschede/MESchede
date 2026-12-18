"""Report every PLC stock change via RabbitMQ instead of per order unit."""

import sqlalchemy as sa
from alembic import op


revision = "plc_storage_events_01"
down_revision = "webhooks_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_storage_outbox_unit_delta", "storage_outbox_event", type_="check")
    op.add_column("storage_outbox_event", sa.Column(
        "event_type", sa.String(length=16), nullable=False, server_default="delta",
    ))
    op.add_column("storage_outbox_event", sa.Column("item", sa.String(length=64), nullable=True))
    op.add_column("storage_outbox_event", sa.Column("quantity", sa.Integer(), nullable=True))
    op.alter_column("storage_outbox_event", "product_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column("storage_outbox_event", "quantity_delta", existing_type=sa.Integer(), nullable=True)
    op.create_check_constraint(
        "ck_storage_outbox_event_type", "storage_outbox_event", "event_type IN ('delta', 'snapshot')",
    )
    op.create_check_constraint(
        "ck_storage_outbox_target", "storage_outbox_event", "product_id IS NOT NULL OR item IS NOT NULL",
    )
    op.create_table(
        "plc_storage_state",
        sa.Column("item", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("plc_storage_state")
    op.execute("DELETE FROM storage_outbox_event WHERE product_id IS NULL OR quantity_delta IS NULL")
    op.drop_constraint("ck_storage_outbox_target", "storage_outbox_event", type_="check")
    op.drop_constraint("ck_storage_outbox_event_type", "storage_outbox_event", type_="check")
    op.alter_column("storage_outbox_event", "quantity_delta", existing_type=sa.Integer(), nullable=False)
    op.alter_column("storage_outbox_event", "product_id", existing_type=sa.Integer(), nullable=False)
    op.drop_column("storage_outbox_event", "quantity")
    op.drop_column("storage_outbox_event", "item")
    op.drop_column("storage_outbox_event", "event_type")
    op.create_check_constraint(
        "ck_storage_outbox_unit_delta", "storage_outbox_event", "quantity_delta IN (-1, 1)",
    )
