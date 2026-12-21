# Part of Odoo. See LICENSE file for full copyright and licensing details.

"""Unit tests for the Pay By Bank payment method.

The consumer picks their bank on the Buckaroo Hosted Payment Page, so the Pay
request carries the billing ``CountryCode`` and no ``Issuer``. These tests run
the real SDK builder with only the HTTP call patched, so they also catch the
SDK dropping ``CountryCode`` or demanding an issuer.
"""

from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.fields import Command
from odoo.tests import tagged

from .common import BuckarooOfficialCommon, make_mock_response

_POST = "buckaroo.builders.base_builder.BaseBuilder._post_transaction"


@tagged("post_install", "-at_install")
class TestPayByBankPaymentCreation(BuckarooOfficialCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.paybybank = cls.env.ref("payment_buckaroo_official.payment_method_paybybank")
        cls.buckaroo.payment_method_ids = [Command.link(cls.paybybank.id)]

    def _partner(self, country_xml_id):
        return self.env["res.partner"].create(
            {
                "name": "Jan de Vries",
                "email": "jan@example.com",
                "country_id": self.env.ref(country_xml_id).id if country_xml_id else False,
            }
        )

    def _create_tx(self, partner, method=None, reference="PBB-TX-001"):
        return self.env["payment.transaction"].create(
            {
                "provider_id": self.buckaroo.id,
                "payment_method_id": (method or self.paybybank).id,
                "reference": reference,
                "amount": 100.0,
                "currency_id": self.currency_euro.id,
                "partner_id": partner.id,
                "operation": "online_redirect",
            }
        )

    def _pay(self, tx, method=None):
        """Run the payment through the real SDK builder and return the
        service block of the request it would post."""
        response = make_mock_response()
        with patch(_POST, return_value=response) as mock_post:
            result = (method or self.paybybank)._buckaroo_create_payment(tx, MagicMock())
        self.assertEqual(result, response)
        request_data = mock_post.call_args[0][0]
        return request_data["Services"]["ServiceList"][0]

    @staticmethod
    def _params(service):
        return {p["Name"]: p["Value"] for p in service.get("Parameters") or []}

    def test_dutch_billing_address_sends_nl_and_no_issuer(self):
        service = self._pay(self._create_tx(self._partner("base.nl")))

        self.assertEqual(service["Name"], "PayByBank")
        self.assertEqual(service["Action"], "Pay")
        self.assertEqual(self._params(service), {"CountryCode": "NL"})

    def test_belgian_billing_address_sends_be(self):
        service = self._pay(self._create_tx(self._partner("base.be"), reference="PBB-TX-BE"))

        self.assertEqual(self._params(service), {"CountryCode": "BE"})

    def test_unsupported_or_missing_country_is_refused(self):
        for country in ("base.de", None):
            with self.subTest(country=country):
                tx = self._create_tx(self._partner(country), reference=f"PBB-TX-{country}")
                with patch(_POST) as mock_post, self.assertRaises(ValidationError):
                    self.paybybank._buckaroo_create_payment(tx, MagicMock())
                mock_post.assert_not_called()

    def test_other_method_keeps_generic_path(self):
        tx = self._create_tx(self._partner("base.nl"), method=self.ideal, reference="PBB-TX-IDEAL")

        service = self._pay(tx, method=self.ideal)

        self.assertEqual(service["Name"], "ideal")
        self.assertNotIn("CountryCode", self._params(service))


@tagged("post_install", "-at_install")
class TestPayByBankAvailability(BuckarooOfficialCommon):
    """Buckaroo receives the order's billing address, so Pay By Bank follows
    the invoice address country, not the country of the paying customer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.paybybank = cls.env.ref("payment_buckaroo_official.payment_method_paybybank")
        cls.paybybank.active = True
        cls.buckaroo.payment_method_ids = [Command.link(cls.paybybank.id)]
        cls.product = cls.env["product.product"].create({"name": "Desk"})

    def _partner(self, country_xml_id, parent=None):
        return self.env["res.partner"].create(
            {
                "name": "Jan de Vries",
                "country_id": self.env.ref(country_xml_id).id,
                "parent_id": parent.id if parent else False,
                "type": "invoice" if parent else "contact",
            }
        )

    def _available(self, customer_country, invoice_country):
        customer = self._partner(customer_country)
        order = self.env["sale.order"].create(
            {
                "partner_id": customer.id,
                "partner_invoice_id": self._partner(invoice_country, parent=customer).id,
                "order_line": [
                    Command.create(
                        {"product_id": self.product.id, "product_uom_qty": 1, "price_unit": 50}
                    )
                ],
            }
        )
        return self.env["payment.method"]._get_compatible_payment_methods(
            self.buckaroo.ids,
            customer.id,
            currency_id=self.currency_euro.id,
            sale_order_id=order.id,
        )

    def test_hidden_for_dutch_customer_with_german_invoice_address(self):
        self.assertNotIn(self.paybybank, self._available("base.nl", "base.de"))

    def test_shown_for_german_customer_with_dutch_invoice_address(self):
        methods = self._available("base.de", "base.nl")

        self.assertIn(self.paybybank, methods)
        self.assertIn(self.ideal, methods)

    def test_shown_for_dutch_customer_and_invoice_address(self):
        self.assertIn(self.paybybank, self._available("base.nl", "base.nl"))
