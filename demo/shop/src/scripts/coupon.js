import { COUPON_CODE, COUPON_PRODUCT, DISCOUNT_CENTS } from './store.js';

// A coupon is valid for one code and one eligible product (design: synthetic storefront).
export function applyCoupon(raw, items) {
  const code = String(raw).trim().toUpperCase();
  if (code !== COUPON_CODE) {
    return { ok: false, error: 'Invalid coupon', discount_cents: 0 };
  }
  if (!items.some((item) => item.id === COUPON_PRODUCT)) {
    return { ok: false, error: 'Coupon not eligible for these items', discount_cents: 0 };
  }
  const subtotal = items.reduce((sum, item) => sum + item.price_cents * item.qty, 0);
  return { ok: true, error: '', discount_cents: Math.min(DISCOUNT_CENTS, subtotal) };
}
