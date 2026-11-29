"""the balance the owner says they have in hand, and when they said it

Revision ID: d5f7a9b1c346
Revises: c4e6a8b0d235
Create Date: 2026-11-19 09:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'd5f7a9b1c346'
down_revision = 'c4e6a8b0d235'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tenants", sa.Column("cash_balance", sa.Numeric(18, 2), nullable=True))
    op.add_column("tenants", sa.Column("cash_balance_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("tenants", "cash_balance_at")
    op.drop_column("tenants", "cash_balance")
