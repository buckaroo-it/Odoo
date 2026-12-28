# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

from psycopg2.errors import UniqueViolation

from buckaroo.services.payment_service import PaymentService

from odoo import SUPERUSER_ID, _, fields, models
from odoo.addons.payment import utils as payment_utils
from odoo.addons.website_sale.models.website import CART_SESSION_CACHE_KEY
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.http import request

from ..utils import const

_logger = logging.getLogger(__name__)


class PaymentMethodGiftcard(models.Model):
    _inherit = "payment.method"

    buckaroo_official_giftcard_method = fields.Selection(
        string="Giftcard Method",
        selection=[("redirect", "Redirect"), ("inline", "Inline")],
        default="redirect",
        help="Choose how giftcard payments are handled. "
        "'Redirect' sends the customer to Buckaroo's hosted page. "
        "'Inline' collects the card number and PIN directly on the checkout page.",
    )
    buckaroo_official_giftcard_backend = fields.Selection(
        string="Giftcard Backend",
        selection=[
            ("intersolve", "Intersolve"),
            ("fashioncheque", "Fashioncheque"),
        ],
        help="Backend that processes this giftcard brand. Drives inline "
        "parameter names and refund requirements (Intersolve needs LastName/Email).",
    )
    buckaroo_official_giftcard_cardnumber_param = fields.Char(
        string="Giftcard Card Number Parameter",
        help="Buckaroo SDK parameter name carrying the card number for this brand.",
    )
    buckaroo_official_giftcard_pin_param = fields.Char(
        string="Giftcard PIN Parameter",
        help="Buckaroo SDK parameter name carrying the PIN for this brand.",
    )

    def _is_buckaroo_giftcard(self):
        self.ensure_one()
        return (self.primary_payment_method_id or self).code == "buckaroo_giftcard"

    def _get_compatible_payment_methods(
        self,
        provider_ids,
        partner_id,
        currency_id=None,
        force_tokenization=False,
        is_express_checkout=False,
        report=None,
        **kwargs,
    ):
        payment_methods = super()._get_compatible_payment_methods(
            provider_ids,
            partner_id,
            currency_id=currency_id,
            force_tokenization=force_tokenization,
            is_express_checkout=is_express_checkout,
            report=report,
            **kwargs,
        )
        order = self.env["sale.order"]
        if kwargs.get("sale_order_id"):
            order = order.sudo().browse(kwargs["sale_order_id"]).exists()
        payment_methods = self._buckaroo_surface_giftcard_brands(
            payment_methods, provider_ids, order, report=report, amount=kwargs.get("amount")
        )
        if not order or not order._buckaroo_open_giftcard_group_key():
            return payment_methods

        unavailable = payment_methods.filtered(
            lambda pm: (
                pm._is_linked_to_buckaroo(provider_ids)
                and not pm._buckaroo_supports_giftcard_remainder()
            )
        )
        payment_utils.add_to_report(
            report,
            unavailable,
            available=False,
            reason=_("Cannot pay the rest of an order that is partly paid with a giftcard."),
        )
        return payment_methods - unavailable

    def _buckaroo_supports_giftcard_remainder(self):
        """Whether this method can settle the open amount of a giftcard group.

        Any other payment leaves the group open; Buckaroo then ends it and
        returns the giftcard amount while the order counts it as paid."""
        self.ensure_one()
        if self._is_buckaroo_giftcard():
            # A new hosted giftcard page would open a second group.
            primary = self._buckaroo_giftcard_primary()
            return self != primary and primary.buckaroo_official_giftcard_method == "inline"
        if self.code in const.NO_GIFTCARD_REMAINDER_METHOD_CODES:
            return False
        return self._buckaroo_get_payment_action() != "authorize"

    def _buckaroo_surface_giftcard_brands(
        self, payment_methods, provider_ids, order, report=None, amount=None
    ):
        """In inline mode, replace the giftcard parent with its brands."""
        buckaroo_provider_ids = set(
            self.env["payment.provider"]
            .browse(list(provider_ids))
            .filtered(lambda p: p.code == const.PROVIDER_CODE)
            .ids
        )
        if not buckaroo_provider_ids:
            return payment_methods

        parent = self.env.ref(
            "payment_buckaroo_official.payment_method_giftcard",
            raise_if_not_found=False,
        )
        if not parent:
            return payment_methods

        mode = parent.buckaroo_official_giftcard_method or "redirect"
        if mode != "inline":
            return payment_methods

        # Inline mode: hide the parent picker, surface brand sub-methods so
        # each brand renders its own inline form.
        payment_methods = payment_methods - parent
        surfaced = self.env["payment.method"]
        for brand in parent.brand_ids:
            if brand.provider_ids.filtered(lambda p: p.id in buckaroo_provider_ids):
                surfaced |= brand
        surfaced = surfaced.filtered("active")

        if amount is None and order:
            amount = order.amount_total
        if amount is not None:
            unfiltered = surfaced
            surfaced = surfaced.filtered(
                lambda pm: pm._buckaroo_official_is_amount_compatible(amount, buckaroo_provider_ids)
            )
            payment_utils.add_to_report(
                report,
                unfiltered - surfaced,
                available=False,
                reason=_("Amount outside the Buckaroo payment method limits."),
            )

        return payment_methods | surfaced

    def _buckaroo_giftcard_primary(self):
        """Giftcard parent for *self*; empty recordset for non-giftcard methods."""
        self.ensure_one()
        if not self._is_buckaroo_giftcard():
            return self.browse()
        return self.primary_payment_method_id or self

    def _buckaroo_giftcard_param_names(self):
        """``(cardnumber_param_name, pin_param_name)`` for *self* (a brand)."""
        self.ensure_one()
        return (
            self.buckaroo_official_giftcard_cardnumber_param or "Cardnumber",
            self.buckaroo_official_giftcard_pin_param or "PIN",
        )

    @staticmethod
    def _buckaroo_giftcard_selectable_services(primary, provider):
        """Comma-joined SDK service codes the gateway picker offers: brand
        sub-methods first, then other active top-level methods on the provider."""
        brand_codes = [
            m.buckaroo_official_sdk_service_name for m in primary.brand_ids.filtered("active")
        ]
        other_codes = [
            m.buckaroo_official_sdk_service_name
            for m in provider.payment_method_ids.filtered("active")
            .filtered(lambda m: not m.primary_payment_method_id)
            .filtered(lambda m: m.id != primary.id)
        ]
        return ",".join(dict.fromkeys(c for c in brand_codes + other_codes if c))

    def _buckaroo_create_payment(self, transaction, client):
        self.ensure_one()
        primary = self._buckaroo_giftcard_primary()
        if not primary:
            return super()._buckaroo_create_payment(transaction, client)

        params = self._buckaroo_get_payment_params(transaction)
        params["continue_on_incomplete"] = "1"

        if not self.primary_payment_method_id:
            params["services_selectable_by_client"] = self._buckaroo_giftcard_selectable_services(
                primary,
                transaction.provider_id,
            )
            return PaymentService(client).create_payment("giftcards", params).pay_redirect()

        brand_code = self.buckaroo_official_sdk_service_name
        params["giftcard_name"] = brand_code
        transaction.buckaroo_official_service_code = brand_code

        if (primary.buckaroo_official_giftcard_method or "redirect") != "inline":
            return PaymentService(client).create_payment("giftcards", params).pay()
        return self._buckaroo_create_giftcard_inline(transaction, client, params)

    def _buckaroo_submit_payment(self, builder, transaction, **pay_kwargs):
        group_key = transaction._buckaroo_giftcard_remainder_group_key()
        if group_key:
            # Remainder leg of a giftcard partial: settle it into the existing
            # giftcard group instead of opening a standalone payment. The SDK
            # only knows each method's Pay parameters, so skip its validation.
            transaction.buckaroo_official_group_transaction_key = group_key
            return builder.pay_remainder(original_transaction_key=group_key, validate=False)
        return super()._buckaroo_submit_payment(builder, transaction, **pay_kwargs)

    def _buckaroo_create_giftcard_inline(self, transaction, client, params):
        self.ensure_one()
        ctx = transaction.env.context
        cardnumber = ctx.get("buckaroo_giftcard_cardnumber")
        pin = ctx.get("buckaroo_giftcard_pin")
        if not cardnumber or not pin:
            raise ValidationError(
                _("Giftcard details missing. Please re-enter the card number and PIN.")
            )

        builder = PaymentService(client).create_payment("giftcards", params)
        card_name, pin_name = self._buckaroo_giftcard_param_names()
        builder.add_parameter(card_name, cardnumber)
        builder.add_parameter(pin_name, pin)
        return self._buckaroo_submit_payment(builder, transaction)

    def _buckaroo_handle_no_redirect_response(self, transaction, response):
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_handle_no_redirect_response(transaction, response)

        status_code = (
            response.status.code.code if response.status and response.status.code else None
        )
        if status_code != const.BuckarooStatusCode.SUCCESS:
            return None

        if self._buckaroo_extract_redirect_url(response):
            return None

        transaction.provider_reference = response.key
        transaction._set_done()
        base_url = transaction.provider_id.get_base_url().rstrip("/")
        return {"api_url": f"{base_url}/payment/status"}

    def _buckaroo_handle_redirect_response(self, transaction, response):
        """Inline-mode partial-pay: record the consumed slice, capture the
        group transaction key, then bounce the shopper to ``/shop/payment`` so
        Odoo drives the remainder. The remainder leg is sent as a PayRemainder
        against the captured group key (see ``payment.transaction.
        _buckaroo_giftcard_remainder_group_key``), so Buckaroo settles giftcard
        + remainder as one group transaction without the shopper leaving the
        merchant's checkout."""
        primary = self._buckaroo_giftcard_primary()
        if not primary:
            return super()._buckaroo_handle_redirect_response(transaction, response)
        if (primary.buckaroo_official_giftcard_method or "redirect") != "inline":
            return None
        # Gate on status_code, not is_successful_payment — the SDK reads the
        # FULL order settlement and reports false even when the slice succeeds.
        status_code = (
            response.status.code.code if response.status and response.status.code else None
        )
        if status_code != const.BuckarooStatusCode.SUCCESS:
            return None
        if not (response.required_action and response.required_action.redirect_url):
            return None

        transaction.provider_reference = response.key
        group_key = self._buckaroo_extract_group_transaction_key(response)
        if group_key:
            transaction._buckaroo_join_giftcard_group(group_key)
        consumed = self._buckaroo_giftcard_partial_amount(transaction, response)
        if consumed is None:
            transaction._set_pending()
            _logger.info(
                "Buckaroo giftcard partial-pay for %s: consumed amount unknown "
                "from sync response; left tx pending until webhook arrives",
                transaction.reference,
            )
        else:
            transaction.amount = consumed
            transaction._set_done()
            # /shop/payment bounce skips /payment/status, so post-process must
            # fire inline or account_payment never creates the payment record.
            transaction._post_process()
        base_url = transaction.provider_id.get_base_url().rstrip("/")
        return {"api_url": f"{base_url}/shop/payment"}

    @staticmethod
    def _buckaroo_extract_group_transaction_key(response):
        """Group transaction key from a giftcard partial-pay response, used as
        OriginalTransactionKey on the PayRemainder that settles the open amount.
        Buckaroo returns it under ``RequiredAction.PayRemainderDetails.
        GroupTransaction``; fall back to the first related transaction key.

        Called only after the caller has confirmed ``response.required_action``
        is set, so the attribute is accessed directly."""
        details = response.required_action.pay_remainder_details
        if isinstance(details, dict):
            key = details.get("GroupTransaction")
            if key:
                return key
        related = response.related_transactions
        if related and isinstance(related[0], dict):
            return related[0].get("RelatedTransactionKey")
        return None

    @staticmethod
    def _buckaroo_giftcard_partial_amount(transaction, response):
        """Consumed slice on partial-pay; ``None`` when nothing signals partial.

        Preference: AmountDebit service param, then RemainderAmount, then root
        ``amount_debit`` (only when strictly less than tx.amount — root field
        sometimes mirrors the requested amount instead of the drawn slice).
        """
        debit = response.get_service_parameter("AmountDebit")
        if debit is not None:
            try:
                return float(debit)
            except (TypeError, ValueError):
                pass
        remainder = response.get_service_parameter("RemainderAmount")
        if remainder is not None:
            try:
                return float(transaction.amount) - float(remainder)
            except (TypeError, ValueError):
                pass
        root_debit = getattr(response, "amount_debit", None)
        if root_debit is not None:
            try:
                root_value = float(root_debit)
            except (TypeError, ValueError):
                root_value = None
            currency = transaction.currency_id
            if (
                root_value is not None
                and currency.compare_amounts(root_value, 0) > 0
                and currency.compare_amounts(root_value, transaction.amount) < 0
            ):
                return root_value
        return None

    def _buckaroo_get_refund_params(self, source_tx, refund_tx):
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_get_refund_params(source_tx, refund_tx)
        params = super()._buckaroo_get_refund_params(source_tx, refund_tx)
        brand_code = self._buckaroo_require_giftcard_brand(source_tx)
        params["giftcard_name"] = brand_code
        # In redirect mode source_tx.payment_method_id is the giftcard parent
        # (no backend); resolve the brand sub-method via service code so
        # backend-specific refund params still get injected.
        brand_method = self._buckaroo_resolve_giftcard_brand(brand_code)
        if brand_method.buckaroo_official_giftcard_backend == "intersolve":
            # Plaza rejects Intersolve refunds with status 690 without these.
            target = source_tx.partner_id.commercial_partner_id or source_tx.partner_id
            service_params = params.setdefault("service_parameters", {})
            service_params["LastName"] = self._buckaroo_intersolve_lastname(target)
            email = target.email or source_tx.partner_id.email
            if email:
                service_params["Email"] = email
        return params

    def _buckaroo_resolve_giftcard_brand(self, service_code):
        """Brand sub-method whose SDK service name matches *service_code*."""
        parent = self._buckaroo_giftcard_primary()
        if not parent:
            return self.env["payment.method"]
        return parent.brand_ids.filtered(
            lambda m: m.buckaroo_official_sdk_service_name == service_code
        )[:1]

    @staticmethod
    def _buckaroo_intersolve_lastname(partner):
        """Non-empty LastName for an Intersolve refund."""
        if "lastname" in partner._fields and partner.lastname:
            return partner.lastname
        name = (partner.name or "").strip()
        if not name:
            return "Customer"
        return name.rsplit(" ", 1)[-1] or name

    def _buckaroo_create_refund(self, source_tx, refund_tx, client):
        # Brand codes aren't registered SDK builders; route through "giftcards"
        # so the service entry isn't omitted (gateway rejects with 491).
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_create_refund(source_tx, refund_tx, client)
        params = self._buckaroo_get_refund_params(source_tx, refund_tx)
        return PaymentService(client).create_payment("giftcards", params).refund()

    def _buckaroo_require_giftcard_brand(self, source_tx):
        return self._buckaroo_require_service_code(
            source_tx,
            _(
                "Giftcard brand unknown on the original transaction. The "
                "original may have been recorded before service-code "
                "tracking was enabled."
            ),
        )

    def _buckaroo_extract_amount_data(self, transaction, payment_data):
        # Partial-pay slices are intentionally < tx.amount.
        if self._is_buckaroo_giftcard():
            return None
        return super()._buckaroo_extract_amount_data(transaction, payment_data)

    def _buckaroo_apply_push_identity(self, transaction, payment_data):
        """First-wins: a remainder push must not overwrite the giftcard tx's
        provider_reference or brand."""
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_apply_push_identity(transaction, payment_data)
        txn_key = payment_data.transaction_key
        if txn_key and not transaction.provider_reference:
            transaction.provider_reference = txn_key
        service_code = payment_data.service_code
        if service_code and not transaction.buckaroo_official_service_code:
            transaction.buckaroo_official_service_code = service_code

    def _buckaroo_is_giftcard_group_push(self, transaction, payment_data):
        """Whether the push reports the giftcard group, not one of its payments.

        The group has its own key, names no payment method and has no relation;
        its amount is the total of all payments in it."""
        txn_key = payment_data.transaction_key
        if not self._is_buckaroo_giftcard() or not txn_key:
            return False
        if payment_data.get_partial_payment_relation() or payment_data.get_refund_relation():
            return False
        if txn_key == transaction.sale_order_ids[:1].buckaroo_official_group_transaction_key:
            return True
        return bool(
            not payment_data.service_code
            and transaction.provider_reference
            and transaction.provider_reference != txn_key
        )

    def _buckaroo_is_failed_remainder_push(self, transaction, payment_data):
        """Whether the push reports a failed attempt to pay the rest with another
        method. The group stays open: the customer can try again."""
        if not (payment_data.is_cancelled() or payment_data.is_failed()):
            return False
        if not self._is_buckaroo_giftcard() or not payment_data.get_partial_payment_relation():
            return False
        method = transaction.provider_id.payment_method_ids.filtered(
            lambda m: m.buckaroo_official_sdk_service_name == payment_data.service_code
        )[:1]
        return bool(method) and not method._is_buckaroo_giftcard()

    def _buckaroo_handle_giftcard_group_push(self, transaction, payment_data):
        """Close the group on its final push. A group that was not completed is
        paid back by Buckaroo, so none of its payments count any longer."""
        group_key = payment_data.transaction_key
        if payment_data.is_success():
            transaction._buckaroo_close_giftcard_group(group_key, skip_locked=True)
        elif payment_data.is_cancelled() or payment_data.is_failed():
            _logger.info("Giftcard group of %s ended without full payment", transaction.reference)
            transaction._buckaroo_close_giftcard_group(group_key)
            members = transaction._buckaroo_giftcard_group_transactions(group_key)
            (members | transaction)._buckaroo_cancel_returned_giftcard()

    def _buckaroo_handle_duplicate_push(self, transaction, payment_data):
        """Demote done → cancel when a push with a different txn_key cancels or
        fails, unless it is one attempt to pay the rest of a giftcard group: only
        the end of the group returns the giftcard. Refund-success pushes fall
        through to the base, which spawns the R- child generically for all
        buckaroo methods."""
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_handle_duplicate_push(transaction, payment_data)
        if self._buckaroo_is_giftcard_group_push(transaction, payment_data):
            self._buckaroo_handle_giftcard_group_push(transaction, payment_data)
            return
        if self._buckaroo_handle_giftcard_group_refund(transaction, payment_data):
            return
        txn_key = payment_data.transaction_key
        same_key = not txn_key or txn_key == transaction.provider_reference
        if same_key:
            _logger.info(
                "Skipping duplicate Buckaroo callback for transaction %s (state=%s)",
                transaction.reference,
                transaction.state,
            )
            return
        if payment_data.is_cancelled() or payment_data.is_failed():
            if payment_data.get_partial_payment_relation():
                _logger.info(
                    "Payment for the rest failed for %s; its giftcard group is still open",
                    transaction.reference,
                )
                return
            _logger.info(
                "Giftcard remainder cancelled/failed for %s; demoting tx to cancel",
                transaction.reference,
            )
            transaction._buckaroo_cancel_returned_giftcard()
            return
        return super()._buckaroo_handle_duplicate_push(transaction, payment_data)

    def _buckaroo_handle_giftcard_group_refund(self, transaction, payment_data):
        """Handle the refund push Buckaroo sends when a giftcard group ends.

        The returned payment is cancelled, which already takes it off the order
        and cancels its ``account.payment``; a refund child on top would book the
        same money twice. Returns ``False`` for any other push or refund."""
        refund_relation = payment_data.get_refund_relation()
        if not refund_relation or not payment_data.is_success():
            return False
        target = self._buckaroo_resolve_refund_target(transaction, refund_relation)
        if not target:
            return False
        if target.state == "cancel":
            _logger.info("Refund push for %s: payment already cancelled", target.reference)
            return True
        group_key = target.buckaroo_official_group_transaction_key
        order = target.sale_order_ids[:1]
        amount = payment_data.credit_amount or payment_data.amount or 0.0
        if (
            target.state != "done"
            or not group_key
            or group_key != order._buckaroo_open_giftcard_group_key()
            or target.currency_id.compare_amounts(amount, target.amount) != 0
            or target.child_transaction_ids.filtered(lambda t: t.operation == "refund")
        ):
            return False
        # The refund arrived before the push that ends the group.
        target._buckaroo_cancel_returned_giftcard()
        return True

    def _buckaroo_adjust_amount_on_success(self, transaction, payment_data):
        """Shrink the tx to the actually-drawn slice on a partial-pay push."""
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_adjust_amount_on_success(transaction, payment_data)
        currency = transaction.currency_id
        amount = payment_data.amount
        if not amount:
            return
        if currency.compare_amounts(amount, 0) <= 0:
            return
        group_key = payment_data.get_partial_payment_relation()
        if currency.compare_amounts(amount, transaction.amount) >= 0:
            if group_key:
                transaction.buckaroo_official_group_transaction_key = group_key
            return
        if group_key:
            transaction._buckaroo_join_giftcard_group(group_key)
        transaction.amount = amount

    def _buckaroo_split_remainder_push(self, transaction, payment_data):
        """Spawn a sibling tx for a hosted-picker remainder push, else return
        an empty recordset. Without the split, the remainder slice never
        materializes and the SO stays draft."""
        if not self._is_buckaroo_giftcard():
            return super()._buckaroo_split_remainder_push(transaction, payment_data)
        if not payment_data.is_success():
            return transaction.browse()
        related = payment_data.get_partial_payment_relation()
        if not related:
            return transaction.browse()
        service_code = payment_data.service_code
        if not service_code:
            return transaction.browse()
        txn_key = payment_data.transaction_key
        if not txn_key:
            return transaction.browse()
        existing = transaction.search(
            [
                ("provider_id", "=", transaction.provider_id.id),
                ("provider_reference", "=", txn_key),
            ],
            limit=1,
        )
        if existing:
            # A repeated push belongs to the payment it created. Never process it
            # on the giftcard transaction: that would count the amount twice.
            return existing - transaction
        remainder_method = transaction.provider_id.payment_method_ids.filtered(
            lambda m: m.buckaroo_official_sdk_service_name == service_code
        )[:1]
        if not remainder_method:
            return transaction.browse()
        amount = payment_data.amount or 0.0
        if transaction.currency_id.compare_amounts(amount, 0) <= 0:
            return transaction.browse()
        if transaction.state in ("draft", "pending"):
            # This push came before the giftcard's own push.
            transaction._buckaroo_join_giftcard_group(related)
        sibling_ref = f"{transaction.reference}-GCR-{txn_key}"
        sibling_vals = {
            "provider_id": transaction.provider_id.id,
            "payment_method_id": remainder_method.id,
            "reference": sibling_ref,
            "amount": amount,
            "currency_id": transaction.currency_id.id,
            "partner_id": transaction.partner_id.id,
            "operation": "online_redirect",
            "buckaroo_official_group_transaction_key": related,
            # No source_transaction_id: the remainder is an INDEPENDENT payment
            # leg, not a child of the giftcard tx (same as inline mode). Linking
            # it would make Odoo treat this leg as a refund of the giftcard
            # payment (source_payment_id), understating the giftcard leg's
            # amount_available_for_refund and blocking full credit-note refunds.
            "sale_order_ids": [Command.set(transaction.sale_order_ids.ids)],
        }
        # Concurrent redelivery may race past the existing-check; rely on the
        # reference unique constraint as the final dedupe.
        try:
            with transaction.env.cr.savepoint():
                return transaction.create(sibling_vals)
        except UniqueViolation:
            return transaction.search(
                [
                    ("provider_id", "=", transaction.provider_id.id),
                    ("reference", "=", sibling_ref),
                ],
                limit=1,
            )

    def _buckaroo_failure_message_hint(self, transaction, response, operation, status_code):
        if (
            operation == "refund"
            and status_code == 690
            and transaction._buckaroo_is_intersolve_refund()
        ):
            return _(
                "Buckaroo Plaza rejected this refund (status 690). Intersolve "
                "giftcard refunds require: (a) Intersolve to enable "
                "partial-refund support on your merchant account (contact "
                "Buckaroo support), and (b) the refund request to include the "
                "cardholder's LastName and Email. Verify both are configured."
            )
        return super()._buckaroo_failure_message_hint(transaction, response, operation, status_code)


class PaymentTransactionGiftcard(models.Model):
    _inherit = "payment.transaction"

    buckaroo_official_group_transaction_key = fields.Char(
        string="Buckaroo Giftcard Group Key",
        help="Key of the Buckaroo giftcard group this payment belongs to.",
        readonly=True,
        copy=False,
        index="btree_not_null",
    )

    def _get_specific_processing_values(self, processing_values):
        if self.provider_code == const.PROVIDER_CODE:
            self._buckaroo_check_giftcard_remainder()
        return super()._get_specific_processing_values(processing_values)

    def _buckaroo_check_giftcard_remainder(self):
        """Refuse a payment that cannot settle the open giftcard group exactly.

        Buckaroo charges what is open in the group, whatever amount is sent."""
        self.ensure_one()
        order = self.sale_order_ids[:1]
        if not order._buckaroo_open_giftcard_group_key():
            return
        if not self.payment_method_id._buckaroo_supports_giftcard_remainder():
            raise ValidationError(
                _(
                    "This payment method cannot pay the rest of an order that is partly "
                    "paid with a giftcard. Please choose another payment method."
                )
            )
        open_amount = order._buckaroo_giftcard_group_open_amount()
        if self.currency_id.compare_amounts(self.amount, open_amount) != 0:
            raise ValidationError(
                _(
                    "The order changed after a part was paid with a giftcard. The amount "
                    "still open for that payment is %(amount)s. Please restore the order, or "
                    "try again after the giftcard payment has expired and is returned.",
                    amount=self.currency_id.format(open_amount),
                )
            )

    def _buckaroo_giftcard_remainder_group_key(self):
        """Group transaction key when THIS tx pays the open part of an order
        partly paid with a giftcard — sent as OriginalTransactionKey on a
        PayRemainder so Buckaroo settles it into the giftcard group. Empty for
        the first giftcard slice and for orders without a giftcard partial."""
        self.ensure_one()
        if not self.payment_method_id._buckaroo_supports_giftcard_remainder():
            return False
        return self.sale_order_ids[:1]._buckaroo_open_giftcard_group_key()

    def _buckaroo_join_giftcard_group(self, group_key):
        """Link this tx to the group and remember an unknown group on the order.
        Call before the tx amount is lowered to the part that was paid: that
        amount is the total of the group."""
        self.ensure_one()
        self.buckaroo_official_group_transaction_key = group_key
        order = self.sale_order_ids[:1]
        if order and not order._buckaroo_open_giftcard_group_key():
            order.write(
                {
                    "buckaroo_official_group_transaction_key": group_key,
                    "buckaroo_official_group_amount": self.amount,
                }
            )

    def _buckaroo_close_giftcard_group(self, group_key, skip_locked=False):
        """Forget an ended group, so a next payment does not refer to it.

        Buckaroo can complete the group while the checkout still waits for the
        answer to the last payment, and sends that answer only after this push
        is handled. The checkout holds the order, so waiting for it would let
        the payment time out. With *skip_locked* the order is then left as is: a
        fully paid group has no open amount, so its key is no longer used."""
        orders = self.sale_order_ids.filtered(
            lambda order: order.buckaroo_official_group_transaction_key == group_key
        )
        if skip_locked:
            orders = orders.try_lock_for_update(allow_referencing=True)
        orders.write(
            {
                "buckaroo_official_group_transaction_key": False,
                "buckaroo_official_group_amount": 0.0,
            }
        )

    def _buckaroo_giftcard_group_transactions(self, group_key):
        """Payments of this tx's orders in the given group."""
        return self.sale_order_ids.transaction_ids.filtered(
            lambda tx: tx.buckaroo_official_group_transaction_key == group_key
        )

    def _buckaroo_cancel_returned_giftcard(self):
        """Cancel payments whose money went back to the customer, and tell the
        merchant when that leaves a confirmed order underpaid."""
        returned = self.filtered(
            lambda tx: (
                tx.state == "done"
                and not tx.child_transaction_ids.filtered(
                    lambda child: child.operation == "refund" and child.state == "done"
                )
            )
        )
        for tx in returned:
            tx._set_canceled(extra_allowed_states=("done",))
            tx._post_process()
        for order in returned.sale_order_ids.filtered(lambda order: order.state == "sale"):
            order._buckaroo_flag_returned_giftcard(returned & order.transaction_ids)

    def _apply_updates(self, payment_data):
        method = self.payment_method_id
        if self.provider_code == const.PROVIDER_CODE and self.state in ("draft", "pending"):
            if method._buckaroo_is_giftcard_group_push(self, payment_data):
                if payment_data.is_success():
                    # The group is complete, but the push with the giftcard's own
                    # amount is still to come. This amount is that of the group.
                    _logger.info(
                        "Giftcard group of %s completed; waiting for its push", self.reference
                    )
                    return None
                method._buckaroo_handle_giftcard_group_push(self, payment_data)
            elif method._buckaroo_is_failed_remainder_push(self, payment_data):
                _logger.info("Payment for the rest failed for %s", self.reference)
                return None
        return super()._apply_updates(payment_data)


class SaleOrderGiftcard(models.Model):
    _inherit = "sale.order"

    buckaroo_official_group_transaction_key = fields.Char(
        string="Buckaroo Group Transaction Key",
        help="Group transaction key returned by Buckaroo on a giftcard partial "
        "payment. Sent as OriginalTransactionKey on the PayRemainder that "
        "settles the open amount, so the gateway groups giftcard + remainder "
        "as one transaction.",
        copy=False,
    )
    buckaroo_official_group_amount = fields.Monetary(
        string="Buckaroo Group Amount",
        help="Total of the open Buckaroo giftcard group.",
        copy=False,
    )

    def _buckaroo_giftcard_group_open_amount(self):
        """What Buckaroo still has to receive in the giftcard group."""
        self.ensure_one()
        group_key = self.buckaroo_official_group_transaction_key
        # Keys stored before the group amount existed were never removed, so they
        # do not tell whether the group is still open.
        if not group_key or not self.buckaroo_official_group_amount:
            return 0.0
        paid = sum(
            self.sudo()
            .transaction_ids.filtered(
                lambda tx: (
                    tx.state == "done" and tx.buckaroo_official_group_transaction_key == group_key
                )
            )
            .mapped("amount")
        )
        return self.currency_id.round(max(0.0, self.buckaroo_official_group_amount - paid))

    def _buckaroo_open_giftcard_group_key(self):
        """Key of the giftcard group that still waits for a payment, or ``False``."""
        if not self or not self.currency_id.compare_amounts(
            self._buckaroo_giftcard_group_open_amount(), 0
        ):
            return False
        return self.buckaroo_official_group_transaction_key

    def _buckaroo_giftcard_group_method(self):
        """Giftcard method that opened the open group; empty without one."""
        self.ensure_one()
        group_key = self._buckaroo_open_giftcard_group_key()
        if not group_key:
            return self.env["payment.method"]
        return (
            self.sudo()
            .transaction_ids.filtered(
                lambda tx: tx.buckaroo_official_group_transaction_key == group_key
            )
            .sorted("id")[:1]
            .payment_method_id
        )

    def _buckaroo_flag_returned_giftcard(self, transactions):
        """Warn the merchant that a confirmed order is no longer fully paid."""
        self.ensure_one()
        # Not recomputed when only the state of a transaction changes.
        self.invalidate_recordset(["amount_paid"])
        if self.currency_id.compare_amounts(self.amount_paid, self.amount_total) >= 0:
            return
        amount = sum(transactions.mapped("amount"))
        message = _(
            "%(amount)s paid with a giftcard was returned to the customer after this order "
            "was confirmed. Check the payment before you deliver.",
            amount=self.currency_id.format(amount),
        )
        # Pushes come in as the public user; the note is the system's.
        order = self.with_user(SUPERUSER_ID)
        order.message_post(body=message)
        order.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=_("Giftcard payment returned"),
            note=message,
            user_id=self.user_id.id or self.team_id.user_id.id,
        )

    def _buckaroo_partial_payment_remainder(self):
        """``amount_total - amount_paid`` when partly paid (>0 paid, < total);
        ``0.0`` otherwise. Single source of truth for the partial-payment
        predicate used in the giftcard controller, sale_order helpers, and QWeb."""
        self.ensure_one()
        currency = self.currency_id
        if currency.compare_amounts(self.amount_paid, 0) <= 0:
            return 0.0
        if currency.compare_amounts(self.amount_paid, self.amount_total) >= 0:
            return 0.0
        return self.amount_total - self.amount_paid

    def _buckaroo_giftcard_done_transactions(self):
        self.ensure_one()
        return self.sudo().transaction_ids.filtered(
            lambda t: (
                t.state == "done"
                and t.provider_id.code == const.PROVIDER_CODE
                and t.payment_method_id._is_buckaroo_giftcard()
            )
        )

    def _buckaroo_has_giftcard_pending_remainder(self):
        self.ensure_one()
        if not self._buckaroo_partial_payment_remainder():
            return False
        return bool(self._buckaroo_giftcard_done_transactions())


class WebsiteGiftcard(models.Model):
    _inherit = "website"

    def _get_and_cache_current_cart(self):
        cached_id = request.session.get(CART_SESSION_CACHE_KEY) if request else None

        cart_sudo = super()._get_and_cache_current_cart()
        if cart_sudo or not cached_id:
            return cart_sudo

        candidate = self.env["sale.order"].sudo().browse(cached_id).exists()
        if not candidate or not candidate._buckaroo_has_giftcard_pending_remainder():
            return cart_sudo

        user = request.env.user
        if user and not user._is_public():
            owner = candidate.partner_id.commercial_partner_id or candidate.partner_id
            shopper = user.partner_id.commercial_partner_id or user.partner_id
            if owner != shopper:
                return cart_sudo

        request.session[CART_SESSION_CACHE_KEY] = candidate.id
        return candidate


class AccountMoveGiftcard(models.Model):
    _inherit = "account.move"

    def _buckaroo_handle_multi_tx_refund(self, transactions):
        """Distribute a credit note amount across giftcard + remainder
        transactions instead of refunding each leg in full. Returns the
        refund action, or ``None`` when no leg is a giftcard tx."""
        self.ensure_one()
        if not any(tx.payment_method_id._is_buckaroo_giftcard() for tx in transactions):
            return None
        currency = self.currency_id
        remaining = abs(self.amount_total)
        available = {
            tx.id: tx.payment_id.amount_available_for_refund if tx.payment_id else 0.0
            for tx in transactions
        }
        sum_available = sum(available.values())
        if currency.compare_amounts(sum_available, remaining) < 0:
            raise UserError(
                _(
                    "Credit note %(cn)s exceeds the total available for refund "
                    "on linked Buckaroo transactions (%(avail)s). Some legs may "
                    "already be refunded or in error. Refund individual payments "
                    "from the payment record instead.",
                    cn=currency.format(remaining),
                    avail=currency.format(sum_available),
                )
            )
        ordered = transactions.sorted(lambda t: available.get(t.id, 0.0), reverse=True)
        refunded_txs_sudo = self.env["payment.transaction"].sudo()
        for tx in ordered:
            if currency.compare_amounts(remaining, 0) <= 0:
                break
            tx_available = available.get(tx.id, 0.0)
            if currency.compare_amounts(tx_available, 0) <= 0:
                continue
            take = min(tx_available, remaining)
            refunded_txs_sudo |= (
                tx.sudo().with_context(payment_backend_action=True)._refund(amount_to_refund=take)
            )
            remaining = currency.round(remaining - take)
        return refunded_txs_sudo._build_action_feedback_notification()
