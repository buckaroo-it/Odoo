# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

from odoo import SUPERUSER_ID, api
from odoo.fields import Command

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Offer Pay By Bank to existing Buckaroo providers, switched off.

    The provider's ``payment_method_ids`` is seeded once on install, so an
    upgrade creates the new method without linking it. Link it to every
    Buckaroo provider and leave it inactive so merchants enable it themselves.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    method = env.ref("payment_buckaroo_official.payment_method_paybybank", raise_if_not_found=False)
    if not method:
        return
    providers = (
        env["payment.provider"]
        .with_context(active_test=False)
        .search([("code", "=", "buckaroo_official")])
    )
    providers.write({"payment_method_ids": [Command.link(method.id)]})
    method.active = False
    _logger.info(
        "Linked the inactive Pay By Bank method to %s Buckaroo provider(s).", len(providers)
    )
