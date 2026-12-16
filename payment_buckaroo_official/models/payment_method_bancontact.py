# Part of Odoo. See LICENSE file for full copyright and licensing details.

from buckaroo.services.payment_service import PaymentService

from odoo import fields, models

# Buckaroo service a Bancontact card is paid with.
BANCONTACT_SERVICE = "bancontactmrcash"
# The SDK only offers PayWithToken on its credit card builder, which sends the
# service named in ``brand``; a Bancontact Hosted Fields session goes through it.
TOKEN_SDK_METHOD = "creditcard"


class PaymentMethodBancontact(models.Model):
    _inherit = "payment.method"

    buckaroo_official_bancontact_method = fields.Selection(
        string="Bancontact Method",
        selection=[("redirect", "Redirect"), ("inline", "Inline (Hosted Fields)")],
        default="redirect",
        help="Choose how Bancontact payments are handled. "
        "'Redirect' sends the customer to Buckaroo's hosted payment page. "
        "'Inline (Hosted Fields)' embeds the Bancontact card fields directly on your "
        "checkout page.",
    )
    buckaroo_official_bancontact_hosted_fields_client_id = fields.Char(
        string="Bancontact Hosted Fields Client ID",
        help="OAuth Client ID for Bancontact Hosted Fields. "
        "Find this in Buckaroo Plaza > Settings > Token Registration.",
        copy=False,
    )
    buckaroo_official_bancontact_hosted_fields_client_secret = fields.Char(
        string="Bancontact Hosted Fields Client Secret",
        help="OAuth Client Secret for Bancontact Hosted Fields. "
        "Find this in Buckaroo Plaza > Settings > Token Registration.",
        copy=False,
        groups="base.group_system",
    )

    def _buckaroo_hosted_fields_credentials(self):
        if self.code != "buckaroo_bancontact":
            return super()._buckaroo_hosted_fields_credentials()
        return (
            self.buckaroo_official_bancontact_hosted_fields_client_id,
            self.buckaroo_official_bancontact_hosted_fields_client_secret,
        )

    def _buckaroo_create_payment(self, transaction, client):
        """Pay a Bancontact card entered in the Hosted Fields with PayWithToken;
        without a Hosted Fields session, keep the redirect Pay."""
        if self.code != "buckaroo_bancontact":
            return super()._buckaroo_create_payment(transaction, client)

        session_id, _service = self._buckaroo_pop_hosted_fields_session()
        if not session_id:
            return super()._buckaroo_create_payment(transaction, client)

        params = self._buckaroo_get_payment_params(transaction)
        params["brand"] = BANCONTACT_SERVICE
        # Refunds name the service of the payment; keep it even if the push
        # omits the service code.
        transaction.buckaroo_official_service_code = BANCONTACT_SERVICE
        builder = PaymentService(client).create_payment(TOKEN_SDK_METHOD, params)
        builder.add_parameter("SessionId", session_id)
        return builder.payWithToken()
