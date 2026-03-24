/**
 * Stripe billing helpers for the HireNova frontend.
 *
 * We never load the Stripe.js SDK directly here — all payment processing
 * happens on Stripe's hosted Checkout page. The frontend only needs to:
 *   1. Request a Checkout session URL from our API
 *   2. Redirect the user to that URL
 *   3. Handle the ?billing=success / ?billing=cancelled return params
 */
import api from './api'

/**
 * Redirect the user to Stripe Checkout for the given tier.
 *
 * @param {'pro'|'business'} tier
 * @throws {Error} if the API call fails or returns no URL
 */
export async function startCheckout(tier) {
  const { data } = await api.post('/billing/checkout', { tier })
  if (!data.checkout_url) throw new Error('No checkout URL returned')
  window.location.href = data.checkout_url
}

/**
 * Fetch the current plan, usage, and limits from the API.
 *
 * @returns {Promise<{
 *   plan: string,
 *   subscription_status: string|null,
 *   next_billing_date: string|null,
 *   limits: object,
 *   usage: object,
 *   features: string[],
 *   available_upgrades: object[]
 * }>}
 */
export async function fetchBillingStatus() {
  const { data } = await api.get('/billing/status')
  return data
}
