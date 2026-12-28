# Part of Odoo. See LICENSE file for full copyright and licensing details.

from buckaroo.services.payment_service import PaymentService

from odoo import _, models
from odoo.exceptions import ValidationError

SUPPORTED_COUNTRY_CODES = ("NL", "BE")


class PaymentMethodPayByBank(models.Model):
    _inherit = "payment.method"

    def _buckaroo_create_payment(self, transaction, client):
        if self.code != "buckaroo_paybybank":
            return super()._buckaroo_create_payment(transaction, client)

        # Buckaroo shows the bank list for this country on its hosted page.
        country_code = transaction.partner_id.country_id.code
        if country_code not in SUPPORTED_COUNTRY_CODES:
            raise ValidationError(
                _(
                    "Pay By Bank is only available for billing addresses in the Netherlands or Belgium."
                )
            )

        params = self._buckaroo_get_payment_params(transaction)
        builder = PaymentService(client).create_payment(
            self.buckaroo_official_sdk_service_name,
            params,
        )
        builder.add_parameter("CountryCode", country_code)

        # The SDK's PayByBank builder only knows a required ``issuer`` and would
        # drop ``CountryCode`` and then fail on the missing issuer. The bank is
        # chosen on the Hosted Payment Page, so skip its parameter validation.
        return self._buckaroo_submit_payment(builder, transaction, validate=False)
