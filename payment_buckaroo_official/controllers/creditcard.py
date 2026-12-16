# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo.http import request, route

from odoo.addons.website_sale.controllers.payment import PaymentPortal


class CreditCardPaymentPortal(PaymentPortal):
    @route(
        "/shop/payment/transaction/<int:order_id>",
        type="jsonrpc",
        auth="public",
        website=True,
    )
    def shop_payment_transaction(self, order_id, access_token, **kwargs):
        cc_brand = kwargs.pop("buckaroo_cc_brand", None)
        if cc_brand and len(cc_brand) <= 64:
            # Format guard only; the authoritative whitelist check against the
            # configured brands happens in payment_method_creditcard.
            request.session["buckaroo_cc_brand"] = cc_brand
        return super().shop_payment_transaction(order_id, access_token, **kwargs)
