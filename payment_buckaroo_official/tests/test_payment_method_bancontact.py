# Part of Odoo. See LICENSE file for full copyright and licensing details.

"""Unit tests for Bancontact Hosted Fields.

A Bancontact card entered in the Hosted Fields is paid with the service
``bancontactmrcash`` and the Hosted Fields ``SessionId`` through
``PayWithToken``; without a session, Bancontact keeps the redirect Pay. The
payment tests run the real SDK builder with only the HTTP call patched, so
they also catch the SDK dropping ``SessionId``.
"""

from unittest.mock import MagicMock, patch

from werkzeug.exceptions import BadRequest

import odoo.http
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import BuckarooOfficialCommon, make_mock_response

_POST = "buckaroo.builders.base_builder.BaseBuilder._post_transaction"
_CONTROLLERS = "odoo.addons.payment_buckaroo_official.controllers.hosted_fields"
_PORTAL = "odoo.addons.payment.controllers.portal"
# ``Controller.env`` (read by ``_()``) binds its own ``request``.
_ROUTING_REQUEST = "odoo.http.routing_map.request"


def _mock_request(session, env=None):
    mock_request = MagicMock()
    mock_request.session = session
    if env is not None:
        mock_request.env = env
    return mock_request


@tagged("post_install", "-at_install")
class TestBancontactHostedFieldsSettings(BuckarooOfficialCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bancontact = cls._pm("buckaroo_bancontact")

    def test_method_defaults_to_redirect(self):
        defaults = self.env["payment.method"].default_get(["buckaroo_official_bancontact_method"])
        self.assertEqual(defaults["buckaroo_official_bancontact_method"], "redirect")

    def test_method_accepts_inline(self):
        self.bancontact.buckaroo_official_bancontact_method = "inline"
        self.assertEqual(self.bancontact.buckaroo_official_bancontact_method, "inline")

    def test_client_secret_is_admin_only_and_not_copied(self):
        field = self.bancontact._fields["buckaroo_official_bancontact_hosted_fields_client_secret"]
        self.assertEqual(field.groups, "base.group_system")
        self.assertFalse(field.copy)
        self.assertFalse(
            self.bancontact._fields["buckaroo_official_bancontact_hosted_fields_client_id"].copy
        )

    def test_credentials_are_bancontact_own(self):
        """Bancontact has its own Hosted Fields credentials, separate from the
        Credit Card ones."""
        creditcard = self._pm("buckaroo_creditcard")
        creditcard.write(
            {
                "buckaroo_official_hosted_fields_client_id": "cc_id",
                "buckaroo_official_hosted_fields_client_secret": "cc_secret",
            }
        )
        self.bancontact.write(
            {
                "buckaroo_official_bancontact_hosted_fields_client_id": "bc_id",
                "buckaroo_official_bancontact_hosted_fields_client_secret": "bc_secret",
            }
        )

        self.assertEqual(
            self.bancontact._buckaroo_hosted_fields_credentials(), ("bc_id", "bc_secret")
        )
        self.assertEqual(creditcard._buckaroo_hosted_fields_credentials(), ("cc_id", "cc_secret"))

    def test_methods_without_hosted_fields_have_no_credentials(self):
        self.assertIsNone(self.ideal._buckaroo_hosted_fields_credentials())


@tagged("post_install", "-at_install")
class TestBancontactPaymentCreation(BuckarooOfficialCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bancontact = cls._pm("buckaroo_bancontact")
        cls.creditcard = cls._pm("buckaroo_creditcard")

    def _create_tx(self, method=None, reference="BC-TX-001"):
        # The payment flow writes the transaction with ``payment_safe_write``.
        return (
            self.env["payment.transaction"]
            .with_context(payment_safe_write=True)
            .create(
                {
                    "provider_id": self.buckaroo.id,
                    "payment_method_id": (method or self.bancontact).id,
                    "reference": reference,
                    "amount": 39.0,
                    "currency_id": self.currency_euro.id,
                    "partner_id": self.partner.id,
                    "operation": "online_redirect",
                }
            )
        )

    def _hf_session(self, method, session_id="hf-session-token", service="bancontactmrcash"):
        return {
            "buckaroo_hf_session_id": session_id,
            "buckaroo_hf_service": service,
            "buckaroo_hf_payment_method_id": method.id,
        }

    def _pay(self, tx, session, method=None):
        """Run the payment through the real SDK builder and return the service
        block of the request it would post."""
        response = make_mock_response()
        with (
            patch(_POST, return_value=response) as mock_post,
            patch.object(odoo.http, "request", _mock_request(session)),
        ):
            result = (method or self.bancontact)._buckaroo_create_payment(tx, MagicMock())
        self.assertEqual(result, response)
        request_data = mock_post.call_args[0][0]
        return request_data["Services"]["ServiceList"][0]

    @staticmethod
    def _params(service):
        return {p["Name"]: p["Value"] for p in service.get("Parameters") or []}

    def test_without_session_keeps_redirect_pay(self):
        service = self._pay(self._create_tx(), session={})

        self.assertEqual(service["Name"], "bancontactmrcash")
        self.assertEqual(service["Action"], "Pay")
        self.assertNotIn("SessionId", self._params(service))

    def test_hosted_fields_session_pays_with_token(self):
        tx = self._create_tx()
        session = self._hf_session(self.bancontact)

        service = self._pay(tx, session)

        self.assertEqual(service["Name"], "bancontactmrcash")
        self.assertEqual(service["Action"], "PayWithToken")
        self.assertEqual(self._params(service), {"SessionId": "hf-session-token"})
        self.assertEqual(tx.buckaroo_official_service_code, "bancontactmrcash")
        self.assertEqual(session, {}, "The Hosted Fields session must be used only once.")

    def test_service_sent_by_the_browser_is_ignored(self):
        """The service is always bancontactmrcash, whatever the browser posts."""
        session = self._hf_session(self.bancontact, service="visa")

        service = self._pay(self._create_tx(), session)

        self.assertEqual(service["Name"], "bancontactmrcash")
        self.assertEqual(service["Action"], "PayWithToken")

    def test_credit_card_session_does_not_pay_bancontact(self):
        session = self._hf_session(self.creditcard, service="visa")

        service = self._pay(self._create_tx(), session)

        self.assertEqual(service["Action"], "Pay")
        self.assertNotIn("SessionId", self._params(service))
        self.assertEqual(session, {}, "A session for another method must be discarded.")

    def test_bancontact_session_does_not_pay_credit_card(self):
        """A Credit Card transaction with a Bancontact session falls back to
        the redirect flow, which needs a card brand."""
        tx = self._create_tx(method=self.creditcard, reference="BC-TX-CC")
        session = self._hf_session(self.bancontact)

        with (
            patch(_POST) as mock_post,
            patch.object(odoo.http, "request", _mock_request(session)),
            self.assertRaises(ValidationError),
        ):
            self.creditcard._buckaroo_create_payment(tx, MagicMock())

        mock_post.assert_not_called()

    def test_hosted_fields_payment_refund_uses_bancontact_service(self):
        """The Hosted Fields payment goes through the SDK's creditcard builder;
        its refund must still name the Bancontact service, not creditcard."""
        tx = self._create_tx()
        pay_service = self._pay(tx, self._hf_session(self.bancontact))
        self.assertEqual(pay_service["Action"], "PayWithToken")
        # Buckaroo's response gives the payment its transaction key.
        tx.provider_reference = "HF_TXN_KEY"
        refund_tx = self.env["payment.transaction"].create(
            {
                "provider_id": self.buckaroo.id,
                "payment_method_id": self.bancontact.id,
                "reference": "R-BC-TX-001",
                "amount": -10.0,
                "currency_id": self.currency_euro.id,
                "partner_id": self.partner.id,
                "operation": "refund",
                "source_transaction_id": tx.id,
            }
        )

        with patch(_POST, return_value=make_mock_response()) as mock_post:
            self.bancontact._buckaroo_create_refund(tx, refund_tx, MagicMock())

        request_data = mock_post.call_args[0][0]
        service = request_data["Services"]["ServiceList"][0]
        self.assertEqual(service["Name"], "bancontactmrcash")
        self.assertEqual(service["Action"], "Refund")
        self.assertEqual(request_data["OriginalTransactionKey"], "HF_TXN_KEY")
        self.assertEqual(request_data["AmountCredit"], 10.0)


@tagged("post_install", "-at_install")
class TestBancontactHostedFieldsTokenEndpoint(BuckarooOfficialCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bancontact = cls._pm("buckaroo_bancontact")
        cls.creditcard = cls._pm("buckaroo_creditcard")

    def _call(self, payment_method, oauth=None, provider=None):
        from odoo.addons.payment_buckaroo_official.controllers.hosted_fields import (
            HostedFieldsController,
        )

        mock_request = _mock_request({}, env=self.env)
        oauth = oauth or MagicMock()
        with (
            patch(f"{_CONTROLLERS}.HostedFieldsService", return_value=oauth) as mock_cls,
            patch.object(odoo.http, "request", mock_request),
            patch(_ROUTING_REQUEST, mock_request),
            patch(f"{_CONTROLLERS}.request", new=mock_request),
        ):
            result = HostedFieldsController().hosted_fields_token(
                provider_id=(provider or self.buckaroo).id,
                payment_method_id=payment_method.id,
            )
        return result, mock_cls

    def test_bancontact_token_uses_bancontact_credentials(self):
        self.creditcard.write(
            {
                "buckaroo_official_hosted_fields_client_id": "cc_id",
                "buckaroo_official_hosted_fields_client_secret": "cc_secret",
            }
        )
        self.bancontact.write(
            {
                "buckaroo_official_bancontact_hosted_fields_client_id": "bc_id",
                "buckaroo_official_bancontact_hosted_fields_client_secret": "bc_secret",
            }
        )
        oauth = MagicMock()
        oauth.get_token.return_value = {"access_token": "bc-jwt", "expires_in": 600}

        result, mock_cls = self._call(self.bancontact, oauth)

        mock_cls.assert_called_once_with("bc_id", "bc_secret")
        self.assertEqual(result, {"access_token": "bc-jwt", "expires_in": 600})

    def test_bancontact_without_credentials_returns_error(self):
        self.bancontact.write(
            {
                "buckaroo_official_bancontact_hosted_fields_client_id": False,
                "buckaroo_official_bancontact_hosted_fields_client_secret": False,
            }
        )

        result, mock_cls = self._call(self.bancontact)

        mock_cls.assert_not_called()
        self.assertIn("not configured", result["error"])

    def test_method_without_hosted_fields_returns_error(self):
        result, mock_cls = self._call(self.ideal)

        mock_cls.assert_not_called()
        self.assertIn("does not support Hosted Fields", result["error"])

    def test_provider_of_another_company_returns_error(self):
        other_company = self.env["res.company"].create({"name": "Other Company"})
        other_provider = self.buckaroo.copy({"company_id": other_company.id})

        result, mock_cls = self._call(self.bancontact, provider=other_provider)

        mock_cls.assert_not_called()
        self.assertEqual(result["error"], "Invalid provider.")


@tagged("post_install", "-at_install")
class TestHostedFieldsSessionStorage(BuckarooOfficialCommon):
    """Every transaction route (checkout, payment links, invoices, portal
    orders) validates its kwargs through ``_validate_transaction_kwargs``; the
    Hosted Fields session is taken out there and stored with the payment method
    it was submitted for."""

    def _validate(self, kwargs, additional_allowed_keys=()):
        from odoo.addons.payment_buckaroo_official.controllers.hosted_fields import (
            HostedFieldsPaymentPortal,
        )

        session = {}
        mock_request = _mock_request(session, env=self.env)
        with (
            patch(f"{_CONTROLLERS}.request", new=mock_request),
            patch(f"{_PORTAL}.request", new=mock_request),
        ):
            HostedFieldsPaymentPortal()._validate_transaction_kwargs(
                kwargs, additional_allowed_keys=additional_allowed_keys
            )
        return session

    def test_session_is_stored_with_its_payment_method(self):
        kwargs = {
            "provider_id": 1,
            "payment_method_id": 42,
            "buckaroo_hf_session_id": "hf-session",
            "buckaroo_hf_service": "bancontactmrcash",
        }

        session = self._validate(kwargs)

        self.assertEqual(
            session,
            {
                "buckaroo_hf_session_id": "hf-session",
                "buckaroo_hf_service": "bancontactmrcash",
                "buckaroo_hf_payment_method_id": 42,
            },
        )
        self.assertEqual(
            kwargs,
            {"provider_id": 1, "payment_method_id": 42},
            "The Hosted Fields keys must not reach the transaction creation.",
        )

    def test_route_specific_allowed_keys_still_pass(self):
        """Payment links allow ``reference_prefix``; the override keeps the
        route's own allowed keys."""
        kwargs = {
            "payment_method_id": 42,
            "reference_prefix": "LINK",
            "buckaroo_hf_session_id": "hf-session",
        }

        session = self._validate(kwargs, additional_allowed_keys=("reference_prefix",))

        self.assertEqual(session["buckaroo_hf_session_id"], "hf-session")
        self.assertEqual(kwargs, {"payment_method_id": 42, "reference_prefix": "LINK"})

    def test_other_unknown_keys_are_still_rejected(self):
        kwargs = {
            "payment_method_id": 42,
            "buckaroo_hf_session_id": "hf-session",
            "unexpected": "value",
        }

        with self.assertRaises(BadRequest):
            self._validate(kwargs)

    def test_rejected_kwargs_store_no_session(self):
        from odoo.addons.payment_buckaroo_official.controllers.hosted_fields import (
            HostedFieldsPaymentPortal,
        )

        session = {}
        mock_request = _mock_request(session, env=self.env)
        with (
            patch(f"{_CONTROLLERS}.request", new=mock_request),
            patch(f"{_PORTAL}.request", new=mock_request),
            self.assertRaises(BadRequest),
        ):
            HostedFieldsPaymentPortal()._validate_transaction_kwargs(
                {"buckaroo_hf_session_id": "hf-session", "unexpected": "value"}
            )

        self.assertEqual(session, {})

    def test_without_session_nothing_is_stored(self):
        kwargs = {"payment_method_id": 42}

        session = self._validate(kwargs)

        self.assertEqual(session, {})
        self.assertEqual(kwargs, {"payment_method_id": 42})

    def test_invalid_payment_method_id_matches_no_method(self):
        session = self._validate(
            {"payment_method_id": "not-a-number", "buckaroo_hf_session_id": "hf-session"}
        )

        self.assertEqual(session["buckaroo_hf_payment_method_id"], 0)
