# Part of Odoo. See LICENSE file for full copyright and licensing details.


PROVIDER_CODE = "buckaroo_official"

PICK_METHOD_CONTEXT_KEY = "buckaroo_official_pick_method_id"

# Wallets whose sheet shows (Apple Pay, Google Pay) or authorizes (PayPal)
# an amount up front, before the transaction route adds the method's fee.
WALLET_METHOD_CODES = ("buckaroo_paypal", "buckaroo_applepay", "buckaroo_googlepay")
# The total an Apple Pay / Google Pay sheet showed when the buyer approved it.
WALLET_SHEET_AMOUNT_CONTEXT_KEY = "buckaroo_official_wallet_sheet_amount"
# Set when an Apple Pay / Google Pay token was posted: the sheet total must be too.
WALLET_SHEET_REQUIRED_CONTEXT_KEY = "buckaroo_official_wallet_sheet_required"

# Methods that cannot settle the open amount of a giftcard group: Buckaroo has no
# (web) PayRemainder action for them, or they pay later than the group stays open.
# Buckaroo's card pages open for a PayRemainder but then refuse the payment, and
# Hosted Fields cannot join a group yet (BTI-2327).
NO_GIFTCARD_REMAINDER_METHOD_CODES = (
    "buckaroo_applepay",
    "buckaroo_bancontact",
    "buckaroo_bank_transfer",
    "buckaroo_creditcard",
    "buckaroo_mbway",
    "buckaroo_payconiq",
    "buckaroo_paypermail",
)

DEFAULT_PAYMENT_METHOD_CODES = [
    "buckaroo_ideal",
    "buckaroo_bancontact",
    "buckaroo_wero",
    "buckaroo_eps",
    "buckaroo_belfius",
    "buckaroo_kbc",
    "buckaroo_alipay",
    "buckaroo_wechatpay",
    "buckaroo_payconiq",
    "buckaroo_swish",
    "buckaroo_bizum",
    "buckaroo_mbway",
    "buckaroo_multibanco",
    "buckaroo_paypal",
    "buckaroo_trustly",
    "buckaroo_paybybank",
    "buckaroo_przelewy24",
    "buckaroo_blik",
    "buckaroo_twint",
    "buckaroo_googlepay",
    "buckaroo_applepay",
    "buckaroo_billink",
    "buckaroo_in3",
    "buckaroo_giftcard",
    "buckaroo_klarna",
    "buckaroo_riverty",
    "buckaroo_creditcard",
    "buckaroo_bank_transfer",
    "buckaroo_paypermail",
]


class BuckarooStatusCode:
    """Buckaroo gateway transaction status codes, owned by this addon.

    These are the numeric codes the gateway sends on pushes and API
    responses (``brq_statuscode`` / ``Status.Code.Code``); see
    https://docs.buckaroo.io/docs/statuscodes. Held here as plain integers,
    independent of the Python SDK's ``BuckarooStatusCode``: the SDK renamed
    and renumbered its members in 0.2.0 (e.g. ``CANCELLED_BY_MERCHANT`` moved
    891 -> 691), and this addon compares the raw integers below against the
    mapping, so coupling to the SDK enum would break module import or silently
    shift the state mapping on an SDK bump.
    """

    SUCCESS = 190

    PENDING_INPUT = 790
    PENDING_PROCESSING = 791
    AWAITING_CONSUMER = 792
    ON_HOLD = 793
    PENDING_APPROVAL = 794

    FAILED = 490
    VALIDATION_FAILURE = 491
    TECHNICAL_FAILURE = 492
    REJECTED = 690

    CANCELLED_BY_USER = 890
    CANCELLED_BY_MERCHANT = 891


# Buckaroo status code groupings -> Odoo tx states. Compared against the raw
# integer status code from the push/response, so the values are what matter.
BUCKAROO_STATUS_CODES_MAPPING = {
    "done": frozenset({BuckarooStatusCode.SUCCESS}),
    "pending": frozenset(
        {
            BuckarooStatusCode.PENDING_INPUT,
            BuckarooStatusCode.PENDING_PROCESSING,
            BuckarooStatusCode.AWAITING_CONSUMER,
            BuckarooStatusCode.ON_HOLD,
            BuckarooStatusCode.PENDING_APPROVAL,
        }
    ),
    "cancel": frozenset(
        {
            BuckarooStatusCode.CANCELLED_BY_USER,
            BuckarooStatusCode.CANCELLED_BY_MERCHANT,
        }
    ),
    "error": frozenset(
        {
            BuckarooStatusCode.FAILED,
            BuckarooStatusCode.VALIDATION_FAILURE,
            BuckarooStatusCode.TECHNICAL_FAILURE,
            BuckarooStatusCode.REJECTED,
        }
    ),
}
