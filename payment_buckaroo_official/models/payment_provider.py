# Part of Odoo. See LICENSE file for full copyright and licensing details.

import dataclasses
import json
import logging

import requests as req_lib
from buckaroo.config.buckaroo_config import BuckarooConfig, create_config_from_mode
from buckaroo.http.client import BuckarooApiError

from odoo import _, api, fields, models, release
from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.const import REPORT_REASONS_MAPPING
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.modules.module import get_manifest

from ..utils import const

_logger = logging.getLogger(__name__)


def _buckaroo_official_software_header():
    """Return the ``Software`` header value identifying this plugin and platform.

    Support and reporting use it to tell which plugin and Odoo version a merchant
    runs. The gateway requires the JSON object Buckaroo's other plugins send and
    rejects any other value with HTTP 400.
    """
    return json.dumps(
        {
            "PlatformName": "Odoo",
            # Odoo Online reports its version as e.g. ``saas~19.3``; report plain ``19.3``.
            "PlatformVersion": release.version.removeprefix("saas~"),
            "ModuleSupplier": "Buckaroo",
            "ModuleName": "Odoo",
            "ModuleVersion": get_manifest("payment_buckaroo_official")["version"],
        }
    )


@dataclasses.dataclass
class BuckarooOfficialConfig(BuckarooConfig):
    """SDK config that adds the ``Software`` header to every request.

    The SDK turns these headers into session-level defaults, so setting it here
    covers payments, refunds, captures, cancels and the connection test alike.
    """

    software: str = ""

    def get_request_headers(self):
        headers = super().get_request_headers()
        if self.software:
            headers["Software"] = self.software
        return headers

    @classmethod
    def from_mode(cls, mode):
        """Build the config for ``mode``, keeping the SDK preset's values."""
        preset = create_config_from_mode(mode)
        values = {f.name: getattr(preset, f.name) for f in dataclasses.fields(preset)}
        return cls(software=_buckaroo_official_software_header(), **values)


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    code = fields.Selection(
        selection_add=[(const.PROVIDER_CODE, "Buckaroo")],
        ondelete={const.PROVIDER_CODE: "set default"},
    )
    buckaroo_official_website_key = fields.Char(
        string="Store Key",
        help="The key used to identify the store with Buckaroo Official.",
        required_if_provider=const.PROVIDER_CODE,
        copy=False,
    )
    buckaroo_official_secret_key = fields.Char(
        string="Buckaroo Secret Key",
        required_if_provider=const.PROVIDER_CODE,
        copy=False,
        groups="base.group_system",
    )
    buckaroo_official_transaction_description = fields.Char(
        string="Transaction Description",
        help="Description sent with payment transactions. Supports placeholders: "
        "{order_number}, {shop_name}. "
        "Leave empty to use the transaction reference.",
    )
    buckaroo_official_refund_description = fields.Char(
        string="Refund Description",
        help="Description sent with refund requests. Supports placeholders: "
        "{order_number}, {shop_name}. "
        "Leave empty to use the transaction description above.",
    )

    @api.model
    def _buckaroo_official_express_provider(self, website):
        """The Buckaroo provider the product-page express buttons use on
        *website*: one of the website's company (or shared) and of this website
        (or none). A shopper only gets a published one; internal users also see
        unpublished providers so they can test them."""
        domain = Domain(
            [
                ("code", "=", const.PROVIDER_CODE),
                ("allow_express_checkout", "=", True),
                ("website_id", "in", [False, website.id]),
            ]
        ) & Domain(self._check_company_domain(website.company_id))
        if not self.env.user._is_internal():
            domain &= Domain("is_published", "=", True)
        return self.sudo().search(domain, limit=1)

    def _compute_feature_support_fields(self):
        super()._compute_feature_support_fields()
        self.filtered(lambda p: p.code == const.PROVIDER_CODE).update(
            {
                "support_refund": "partial",
                "support_manual_capture": "full_only",
                "support_express_checkout": True,
            }
        )

    def _get_default_payment_method_codes(self):
        self.ensure_one()
        if self.code != const.PROVIDER_CODE:
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    def _find_available_payment_methods(
        self,
        partner_id,
        *,
        currency_id=None,
        force_tokenization=False,
        is_express_checkout=False,
        report=None,
        **kwargs,
    ):
        payment_methods = super()._find_available_payment_methods(
            partner_id,
            currency_id=currency_id,
            force_tokenization=force_tokenization,
            is_express_checkout=is_express_checkout,
            report=report,
            **kwargs,
        )
        buckaroo_pms = payment_methods.filtered(
            lambda pm: pm.provider_id.code == const.PROVIDER_CODE
        )

        # Core checks the country of the paying partner, but Buckaroo receives
        # the order's billing address, so its methods check that country.
        order = self.env["sale.order"]
        if kwargs.get("sale_order_id"):
            order = order.sudo().browse(kwargs["sale_order_id"]).exists()
        billing_partner = order.partner_invoice_id
        billing_country = billing_partner.country_id
        if (
            billing_country
            and billing_country != self.env["res.partner"].browse(partner_id).country_id
        ):
            billing_pms = (
                super()
                ._find_available_payment_methods(
                    billing_partner.id,
                    currency_id=currency_id,
                    force_tokenization=force_tokenization,
                    is_express_checkout=is_express_checkout,
                    **kwargs,
                )
                .filtered(lambda pm: pm.provider_id.code == const.PROVIDER_CODE)
            )
            payment_utils.add_to_report(report, billing_pms - buckaroo_pms)
            payment_utils.add_to_report(
                report,
                buckaroo_pms - billing_pms,
                available=False,
                reason=REPORT_REASONS_MAPPING["incompatible_country"],
            )
            payment_methods = (payment_methods - buckaroo_pms) | billing_pms
            buckaroo_pms = billing_pms

        if not buckaroo_pms:
            return payment_methods
        return (payment_methods - buckaroo_pms) | buckaroo_pms._buckaroo_official_filter_available(
            self, is_express_checkout=is_express_checkout, report=report, **kwargs
        )

    def _buckaroo_official_get_client(self):
        """Instantiate and return a ``BuckarooClient`` for this provider."""
        self.ensure_one()
        from buckaroo._buckaroo_client import BuckarooClient

        if not self.active:
            raise UserError(_("Cannot process payment: the Buckaroo provider is archived."))
        if not self.buckaroo_official_website_key or not self.buckaroo_official_secret_key:
            raise UserError(
                _("Cannot process payment: the Buckaroo Store Key or Secret Key is missing.")
            )
        mode = "live" if self.is_live else "test"
        return BuckarooClient(
            self.buckaroo_official_website_key,
            self.buckaroo_official_secret_key,
            config=BuckarooOfficialConfig.from_mode(mode),
        )

    def action_buckaroo_official_test_connection(self):
        """Test the connection to the Buckaroo API using the configured credentials."""
        self.ensure_one()
        try:
            client = self._buckaroo_official_get_client()
            is_valid = client.confirm_credential()
        except (BuckarooApiError, req_lib.RequestException) as e:
            raise UserError(_("Connection failed: %s", e))

        if not is_valid:
            raise UserError(_("Connection failed: the Store Key or Secret Key is incorrect."))

        mode = "live" if self.is_live else "test"
        _logger.info("Buckaroo test connection successful (mode=%s).", mode)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Connection successful!"),
                "message": _("Your Buckaroo %s credentials are valid.", mode),
                "type": "success",
                "sticky": False,
            },
        }
