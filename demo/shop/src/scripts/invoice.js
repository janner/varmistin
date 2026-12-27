// The invoice total is what the customer is asked to pay: items, discount and shipping.
export function invoiceTotal({ subtotal_cents, discount_cents, shipping_cents }) {
  return subtotal_cents - discount_cents + shipping_cents;
}
