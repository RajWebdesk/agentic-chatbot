"""allow BigCommerce store connections (plan tasks 9.3 and 9.5; decision D-085)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-11

Changes (docs/PHASE9_DESIGN.md section 7):
  * `store_connections.platform` may now be 'bigcommerce' as well as 'shopify'.
  * For a BigCommerce connection, `shop_domain` holds the STORE HASH (3 to 20 lower-case letters and digits, the part of
    `https://api.bigcommerce.com/stores/<hash>/` that names the store). A new check keeps anything else out, because the value
    becomes part of a request address.
  * The existing Shopify address check is unchanged.

No existing data is changed or deleted (every current row is a Shopify row).
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint('ck_store_connections_platform', 'store_connections', type_='check')
    op.create_check_constraint('ck_store_connections_platform', 'store_connections', "platform IN ('shopify', 'bigcommerce')")
    op.create_check_constraint(
        'ck_store_connections_bigcommerce_hash', 'store_connections',
        "platform <> 'bigcommerce' OR shop_domain ~ '^[a-z0-9]{3,20}$'",
    )


def downgrade() -> None:
    """Downgrade schema. Refuses (the check fails) while a BigCommerce connection still exists."""
    op.drop_constraint('ck_store_connections_bigcommerce_hash', 'store_connections', type_='check')
    op.drop_constraint('ck_store_connections_platform', 'store_connections', type_='check')
    op.create_check_constraint('ck_store_connections_platform', 'store_connections', "platform IN ('shopify')")
