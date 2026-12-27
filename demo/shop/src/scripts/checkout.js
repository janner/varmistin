import { write } from './store.js';

// Creates the order the confirmation page reads. A failing payment must not create one.
export function checkout({ name, items, coupon, subtotal_cents, discount_cents, shipping_cents, failing }) {
  if (!String(name).trim()) {
    return { ok: false, field: 'name', error: 'Name is required' };
  }
  if (failing) {
    return { ok: false, field: 'payment', error: 'Payment failed' };
  }
  const total_cents = subtotal_cents - discount_cents + shipping_cents;
  const order = {
    id: 'O-' + Date.now(),
    name,
    items,
    coupon,
    subtotal_cents,
    discount_cents,
    shipping_cents,
    total_cents,
    charge_cents: total_cents,
  };
  write('shop.order', order);
  return { ok: true, error: '', order };
}
