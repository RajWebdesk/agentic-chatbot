"""allow Magento store connections (plan tasks 9.2 and 9.5; decision D-085)

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-12

Changes (docs/PHASE9_DESIGN.md section 7):
  * `store_connections.platform` may now be 'magento' as well as 'shopify' and 'bigcommerce'.
  * For a Magento connection, `shop_domain` holds the store's public HOST NAME (for example `shop.example.com`). A new check keeps
    out anything that is not a plain host name (no IP address, port, path, user name or query), because our server calls this
    address. The check is a second line of defence: the application also resolves the name before every request and refuses any
    non-public address (see app/commerce/magento/network.py).
  * The existing Shopify and BigCommerce checks are unchanged.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

HOST = r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,23}$"


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint('ck_store_connections_platform', 'store_connections', type_='check')
    op.create_check_constraint('ck_store_connections_platform', 'store_connections', "platform IN ('shopify', 'bigcommerce', 'magento')")
    op.create_check_constraint(
        'ck_store_connections_magento_host', 'store_connections',
        f"platform <> 'magento' OR (shop_domain ~ '{HOST}' AND length(shop_domain) <= 253)",
    )


def downgrade() -> None:
    """Downgrade schema. Refuses (the check fails) while a Magento connection still exists."""
    op.drop_constraint('ck_store_connections_magento_host', 'store_connections', type_='check')
    op.drop_constraint('ck_store_connections_platform', 'store_connections', type_='check')
    op.create_check_constraint('ck_store_connections_platform', 'store_connections', "platform IN ('shopify', 'bigcommerce')")
