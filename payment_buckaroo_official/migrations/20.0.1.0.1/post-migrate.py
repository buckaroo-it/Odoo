# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

METHOD_CODE = "buckaroo_paybybank"


def migrate(cr, version):
    """Offer Pay By Bank to every existing Buckaroo provider, switched off.

    Each provider owns its own payment methods. The upgrade creates Pay By Bank
    only on the provider from the data file, and as active, which would show it
    in the checkout straight away. Copy it to the other Buckaroo providers and
    leave every copy inactive so merchants enable it themselves.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    template = env.ref(
        "payment_buckaroo_official.payment_method_paybybank", raise_if_not_found=False
    )
    if not template:
        return
    template.active = False

    Method = env["payment.method"].with_context(active_test=False)
    providers = (
        env["payment.provider"]
        .with_context(active_test=False)
        .search([("code", "=", "buckaroo_official"), ("id", "!=", template.provider_id.id)])
    )
    for provider in providers:
        if not Method.search_count([("provider_id", "=", provider.id), ("code", "=", METHOD_CODE)]):
            template.copy({"provider_id": provider.id, "active": False})
    _logger.info(
        "Added the inactive Pay By Bank method to %s Buckaroo provider(s).", len(providers) + 1
    )
