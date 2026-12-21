/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { loadJS } from "@web/core/assets";
import { rpc } from "@web/core/network/rpc";
import { patch } from '@web/core/utils/patch';
import { PaymentForm } from '@payment/interactions/payment_form';

const HOSTED_FIELDS_SDK_URL = 'https://hostedfields-externalapi.prod-pci.buckaroo.io/v1/sdk';

const FIELD_STYLE = {
    fontSize: '16px',
    fontFamily: 'Arial, Helvetica, sans-serif',
    textAlign: 'left',
    color: '#212529',
    background: 'transparent',
    placeholderColor: '#adb5bd',
};

/**
 * The Buckaroo payment methods that can be paid in Hosted Fields, by payment
 * method code. Each one has its own container and field ids, so both forms
 * can be on the checkout page at the same time.
 */
const HOSTED_FIELDS_METHODS = {
    buckaroo_creditcard: {
        container: '#o_buckaroo_hosted_fields_container',
        errorIds: {
            cardHolderName: 'buckaroo-cardholder-name-error',
            cardNumber: 'buckaroo-card-number-error',
            expiryDate: 'buckaroo-expiry-error',
            cvc: 'buckaroo-cvc-error',
        },
        /** The card brands configured on the payment method. */
        supportedServices: (container) => {
            const brandsAttr = container.dataset.supportedBrands || '';
            return [...new Set(brandsAttr ? brandsAttr.split(',').filter(Boolean) : [])];
        },
        mount: (sdkClient) => Promise.all([
            sdkClient.mountCardNumber('#buckaroo-card-number', {
                id: 'ccnumber',
                placeHolder: '1234 1234 1234 1234',
                labelSelector: '#buckaroo-card-number-label',
                baseStyling: FIELD_STYLE,
            }),
            sdkClient.mountExpiryDate('#buckaroo-expiry', {
                id: 'ccexpiry',
                placeHolder: 'MM / YY',
                labelSelector: '#buckaroo-expiry-label',
                baseStyling: FIELD_STYLE,
            }),
            sdkClient.mountCvc('#buckaroo-cvc', {
                id: 'cccvc',
                placeHolder: 'CVC',
                labelSelector: '#buckaroo-cvc-label',
                baseStyling: FIELD_STYLE,
            }),
            sdkClient.mountCardHolderName('#buckaroo-cardholder-name', {
                id: 'ccname',
                placeHolder: 'J. Smith',
                labelSelector: '#buckaroo-cardholder-name-label',
                baseStyling: FIELD_STYLE,
            }),
        ]),
        initErrorMessage: () => _t("Could not initialize the credit card form. Please try again."),
    },
    buckaroo_bancontact: {
        container: '#o_buckaroo_bancontact_hosted_fields_container',
        errorIds: {
            cardHolderName: 'buckaroo-bc-cardholder-name-error',
            cardNumber: 'buckaroo-bc-card-number-error',
            expiryDate: 'buckaroo-bc-expiry-error',
            cvc: 'buckaroo-bc-cvc-error',
        },
        supportedServices: () => ['BancontactMrCash'],
        // Bancontact cards have no security code, so no CVC field.
        mount: (sdkClient) => Promise.all([
            sdkClient.mountCardNumber('#buckaroo-bc-card-number', {
                id: 'bcnumber',
                placeHolder: '6703 xxxx xxxx xxxx',
                labelSelector: '#buckaroo-bc-card-number-label',
                baseStyling: FIELD_STYLE,
            }),
            sdkClient.mountExpiryDate('#buckaroo-bc-expiry', {
                id: 'bcexpiry',
                placeHolder: 'MM / YY',
                labelSelector: '#buckaroo-bc-expiry-label',
                baseStyling: FIELD_STYLE,
            }),
            sdkClient.mountCardHolderName('#buckaroo-bc-cardholder-name', {
                id: 'bcname',
                placeHolder: 'J. Smith',
                labelSelector: '#buckaroo-bc-cardholder-name-label',
                baseStyling: FIELD_STYLE,
            }),
        ]),
        initErrorMessage: () => _t("Could not initialize the Bancontact card form. Please try again."),
    },
};

/** The Hosted Fields config of a Buckaroo payment method, or undefined. */
function hostedFieldsMethod(providerCode, paymentMethodCode) {
    if (providerCode !== 'buckaroo_official') {
        return undefined;
    }
    return HOSTED_FIELDS_METHODS[paymentMethodCode];
}

patch(PaymentForm.prototype, {

    /** The Hosted Fields state of one payment method, created on first use. */
    _buckarooHFState(paymentMethodCode) {
        this._buckarooHF ??= {};
        this._buckarooHF[paymentMethodCode] ??= {
            initPromise: null,
            initialized: false,
            sdkClient: null,
            tokenExpiry: 0,
            sessionId: null,
            service: null,
        };
        return this._buckarooHF[paymentMethodCode];
    },

    async _prepareInlineForm(providerId, providerCode, paymentOptionId, paymentMethodCode, flow) {
        const method = hostedFieldsMethod(providerCode, paymentMethodCode);
        if (!method) {
            await super._prepareInlineForm(...arguments);
            return;
        }

        const container = this.el.querySelector(method.container);
        const state = this._buckarooHFState(paymentMethodCode);
        if (!container || state.initialized || state.initPromise) {
            await super._prepareInlineForm(...arguments);
            return;
        }

        const isSecure = window.location.protocol === 'https:'
            || window.location.hostname === 'localhost'
            || window.location.hostname === '127.0.0.1';
        if (!isSecure) {
            await super._prepareInlineForm(...arguments);
            return;
        }

        state.initPromise = this._initBuckarooHostedFields(method, container, state);
    },

    async _initBuckarooHostedFields(method, container, state) {
        try {
            const [, tokenData] = await Promise.all([
                loadJS(HOSTED_FIELDS_SDK_URL),
                rpc('/payment/buckaroo_official/hosted-fields-token', {
                    provider_id: parseInt(container.dataset.providerId),
                    payment_method_id: parseInt(container.dataset.paymentMethodId),
                }),
            ]);
            if (tokenData.error) {
                throw new Error(tokenData.error);
            }

            const sdkClient = new BuckarooHostedFieldsSdk.HFClient(tokenData.access_token);
            state.sdkClient = sdkClient;
            state.tokenExpiry = Date.now() + tokenData.expires_in * 1000;

            const lang = (document.documentElement.lang || 'en').split('_')[0].split('-')[0];
            sdkClient.setLanguage(lang);

            const services = method.supportedServices(container);
            if (services.length) {
                sdkClient.setSupportedServices(services);
            }

            const { cardHolderName, cardNumber, expiryDate, cvc } = method.errorIds;
            await sdkClient.startSession((event) => {
                sdkClient.handleValidation(event, cardHolderName, cardNumber, expiryDate, cvc);
            });

            await method.mount(sdkClient);

            state.initialized = true;
        } catch (error) {
            console.error('Buckaroo Hosted Fields init failed:', error);
            this._displayErrorDialog(_t("Error"), method.initErrorMessage());
            this._enableButton();
        }
    },

    async _initiatePaymentFlow(providerCode, paymentOptionId, paymentMethodCode, flow) {
        const method = hostedFieldsMethod(providerCode, paymentMethodCode);
        if (!method) {
            await super._initiatePaymentFlow(...arguments);
            return;
        }

        if (paymentMethodCode === 'buckaroo_creditcard') {
            const brandSelect = this.el.querySelector('#o_buckaroo_cc_brand');
            if (brandSelect && !brandSelect.value) {
                this._displayErrorDialog(_t("Error"), _t("Please select your card type."));
                this._enableButton();
                return;
            }
        }

        const state = this._buckarooHFState(paymentMethodCode);
        state.sessionId = null;
        state.service = null;
        if (state.initPromise) {
            await state.initPromise;
        }
        if (!state.initialized) {
            await super._initiatePaymentFlow(...arguments);
            return;
        }

        try {
            if (Date.now() >= state.tokenExpiry) {
                this._displayErrorDialog(
                    _t("Error"),
                    _t("Your session has expired. Please refresh the page and try again."),
                );
                this._enableButton();
                return;
            }

            state.sessionId = await state.sdkClient.submitSession();
            state.service = state.sdkClient.getService() || '';
        } catch (error) {
            state.sessionId = null;
            state.service = null;
            this._displayErrorDialog(
                _t("Error"),
                _t("Payment submission failed. Please verify your card details and try again."),
            );
            this._enableButton();
            return;
        }

        await super._initiatePaymentFlow(...arguments);
    },

    _prepareTransactionRouteParams() {
        const params = super._prepareTransactionRouteParams(...arguments);
        const paymentMethodCode = this.paymentContext.paymentMethodCode;
        const method = hostedFieldsMethod(this.paymentContext.providerCode, paymentMethodCode);
        if (!method) {
            return params;
        }
        // Only the session of the payment method being paid with.
        const state = this._buckarooHFState(paymentMethodCode);
        if (state.sessionId) {
            params.buckaroo_hf_session_id = state.sessionId;
            params.buckaroo_hf_service = state.service;
        }
        if (paymentMethodCode === 'buckaroo_creditcard') {
            const brandSelect = this.el.querySelector('#o_buckaroo_cc_brand');
            if (brandSelect && brandSelect.value) {
                params.buckaroo_cc_brand = brandSelect.value;
            }
        }
        return params;
    },
});
