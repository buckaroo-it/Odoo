# Changelog

All notable changes to this project will be documented in this file.

---

## [19.0.1.0.6]

### Changed
- [BTI-2564] After a part payment with a giftcard, the checkout only offers Buckaroo payment methods that can pay the rest of the same order. Credit Card, Bancontact, Apple Pay, Klarna, Bank Transfer, Pay Per Email, Payconiq and MB WAY are not offered for the rest. The payment fee of the giftcard stays on the order, and the fees of other methods are not shown for the rest.

### Fixed
- [BTI-2564] The rest of an order that is partly paid with a giftcard is now always paid within the same Buckaroo giftcard payment, also with Billink, In3, Riverty, PayPal, Trustly, Przelewy24, Google Pay and Pay By Bank. When a part payment is not completed and Buckaroo returns it, Odoo cancels that payment and the customer can pay again. If the order was already confirmed, the salesperson gets a to-do on the order. A failed or cancelled attempt to pay the rest, or a failed refund, no longer cancels the giftcard payment.

---

## [19.0.1.0.5]

### Added
- [BTI-2195] Added Pay By Bank as a payment method for EUR payments with a billing address in the Netherlands or Belgium. The customer chooses their bank on the Buckaroo payment page. Existing databases get the method switched off; enable it in the Buckaroo provider settings.
- [BTI-2316] Added Hosted Fields for Bancontact. With the new Bancontact Method setting on Inline (Hosted Fields), customers enter their Bancontact card number, expiry date and cardholder name directly in the checkout. Bancontact has its own Hosted Fields Client ID and Client Secret. Redirect stays the default, so existing shops are unchanged.

### Changed
- [BTI-2195] Buckaroo payment methods limited to certain countries (In3, Klarna, Riverty and Pay By Bank) now check the country of the order's invoice address in the checkout, instead of the customer's country.
- [BTI-2240] Renewed the description page on the Odoo Apps store.
- [BTI-2245] Replaced the cover image on the Odoo Apps store.
- [BTI-2389] Updated the Buckaroo SDK to 1.2.1.

### Fixed
- [BTI-2316] Credit Card and Bancontact payments through Hosted Fields now also work when paying an invoice, a payment link or an order from the customer portal, not only in the shop checkout.

---

## [19.0.1.0.4]

### Fixed
- [BTI-1778] Apple Pay and Google Pay no longer accept American Express cards. A wallet payment with an American Express card is refused before it reaches Buckaroo.
- [BTI-1850] Replaced the deprecated `t-esc` in the giftcard payment form with `t-out`.
- [BTI-1851] Gave the Apple Pay, Google Pay and PayPal settings and the Buckaroo secret key unique field labels.
- [BTI-1852] Declared the Buckaroo SDK by its PyPI package name, `buckaroo-sdk`, in the manifest.
- [BTI-1998] Riverty orders can now be partially refunded from Odoo. The refund amount is editable, and a partial refund is sent to Riverty as one returned article with that amount and the VAT rate of the order's first product. Existing databases get partial refunds for Riverty on upgrade.
- [BTI-1999] The PayPal Express button now shows on every page and follows the provider's test or live mode. Product-page express buttons are hidden when the provider is unpublished.
- [BTI-2000] Google Pay Express now shows the reason when it can't start the payment.
- [BTI-2182] PayPal now authorizes the amount including the payment fee, or only the open remainder after a partial giftcard payment. The Apple Pay and Google Pay sheets show the fee and the giftcard remainder, and a wallet charge that differs from the total the customer approved is refused.
- [BTI-2184] Refunds made in Plaza that carry their own invoice number are now recorded on the refunded transaction.

---

## [19.0.1.0.3]

### Changed
- [BTI-1465] Renamed the "Buckaroo Min/Max Amount (EUR)" payment method settings to "Minimum amount" and "Maximum amount", and reworded both tooltips to refer to the configured currency instead of EUR.

### Removed
- [BTI-1345] Removed goSettle as a supported payment method. Existing databases keep their historical goSettle transactions; the method is archived on upgrade.

### Fixed
- [BTI-1465] Corrected the Dutch, German and French tooltips of the amount limits, which told merchants to leave the limit at 0,00 instead of empty.
- [BTI-1465] Corrected the Dutch, German and French name of the "Buckaroo Surcharge Amount" field, which was a copy of the maximum amount label.

---

## [19.0.1.0.2]

### Fixed
- [BTI-1403] Preserved merchant payment method settings during module upgrades.

---

## [19.0.1.0.1]

### Changed
- Renamed the "Website key" provider setting to "Store key", matching the name used in Buckaroo Plaza.
- Applied the unified README.md layout for consistent styling across all Buckaroo plugin repos.

---

## [19.0.1.0.0]

First official release of the Buckaroo payment provider for Odoo 19.

### Features
- Accept payments through Buckaroo with 30+ payment methods across Europe.
- Express checkout with Apple Pay, Google Pay and PayPal from the product, cart and shop pages, including live shipping selection.
- Refunds from Odoo, full and partial.
- Authorize and capture flow, with capture and cancel from the order.
- Pay Per Email.
- Optional payment surcharges (payment fees).
- Giftcards with partial payment and a paid-amount summary.
- Buy Now, Pay Later: Klarna, in3, Billink and Riverty.
- Credit card payments with support for multiple card brands.
- Apple Pay domain association served on the `.well-known` route.
- Webhook (push) handling to keep transaction and order status in sync.
- Available in English, Dutch, German and French.

### Payment methods
- iDEAL | Wero
- Bancontact
- Wero
- Credit cards: Visa, Mastercard, American Express, Maestro, Visa Electron, V PAY, Carte Bancaire, Carte Bleue Visa, Dankort, Nexi, PostePay
- PayPal
- Apple Pay
- Google Pay
- Klarna
- in3
- Billink
- Riverty
- Bank Transfer
- Pay Per Email
- Giftcards: VVV Giftcard, Fashioncheque, Boekenbon, Webshop Giftcard, YourGift
- EPS
- Belfius
- KBC
- Przelewy24
- BLIK
- TWINT
- Trustly
- Bizum
- Multibanco
- MB WAY
- Swish
- Payconiq
- Alipay
- WeChat Pay
- goSettle
