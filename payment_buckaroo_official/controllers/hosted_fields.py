# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

from buckaroo.exceptions._buckaroo_error import BuckarooError
from buckaroo.services.hosted_fields_service import HostedFieldsService

from odoo import _, http
from odoo.http import request

from odoo.addons.payment.controllers.portal import PaymentPortal

_logger = logging.getLogger(__name__)


class HostedFieldsPaymentPortal(PaymentPortal):
    def _validate_transaction_kwargs(self, kwargs, additional_allowed_keys=()):
        """Take the Hosted Fields session out of the transaction kwargs.

        Every transaction route (checkout, payment links, invoices, portal
        orders) validates its kwargs here, so the session is handled whichever
        page the payment form is on. It is kept in the HTTP session with the
        payment method it was submitted for; only that method's transaction may
        pay with it.
        """
        hf_session_id = kwargs.pop("buckaroo_hf_session_id", None)
        hf_service = kwargs.pop("buckaroo_hf_service", None)
        super()._validate_transaction_kwargs(
            kwargs, additional_allowed_keys=additional_allowed_keys
        )
        if hf_session_id:
            try:
                payment_method_id = int(kwargs.get("payment_method_id") or 0)
            except (TypeError, ValueError):
                payment_method_id = 0
            request.session["buckaroo_hf_session_id"] = hf_session_id
            request.session["buckaroo_hf_service"] = hf_service or ""
            request.session["buckaroo_hf_payment_method_id"] = payment_method_id


class HostedFieldsController(http.Controller):
    @http.route(
        "/payment/buckaroo_official/hosted-fields-token",
        type="jsonrpc",
        auth="public",
        methods=["POST"],
    )
    def hosted_fields_token(self, provider_id, payment_method_id=None, **_kwargs):
        """Fetch an OAuth token for the Buckaroo Hosted Fields of a payment
        method that offers them (Credit Card, Bancontact). Without
        ``payment_method_id``, the provider's Credit Card method is used."""
        provider_sudo = request.env["payment.provider"].sudo().browse(int(provider_id))
        if (
            not provider_sudo.exists()
            or provider_sudo.code != "buckaroo_official"
            or provider_sudo.company_id != request.env.company
        ):
            return {"error": _("Invalid provider.")}

        if payment_method_id:
            pm_sudo = request.env["payment.method"].sudo().browse(int(payment_method_id))
        else:
            pm_sudo = provider_sudo.payment_method_ids.filtered(
                lambda m: m.code == "buckaroo_creditcard"
            )[:1]
        if not pm_sudo.exists():
            return {"error": _("Payment method not found.")}
        if pm_sudo not in provider_sudo.payment_method_ids:
            return {"error": _("Invalid payment method for this provider.")}
        credentials = pm_sudo._buckaroo_hosted_fields_credentials()
        if credentials is None:
            return {"error": _("Payment method does not support Hosted Fields.")}

        client_id, client_secret = credentials
        if not client_id or not client_secret:
            return {"error": _("Hosted Fields credentials are not configured.")}

        try:
            data = HostedFieldsService(client_id, client_secret).get_token()
            return {
                "access_token": data.get("access_token"),
                "expires_in": data.get("expires_in"),
            }
        except BuckarooError:
            _logger.exception("Failed to fetch Hosted Fields token from Buckaroo")
            return {"error": _("Failed to obtain Hosted Fields token.")}
