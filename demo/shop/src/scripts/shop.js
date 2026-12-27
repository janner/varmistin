import { applyCoupon } from './coupon.js';
import { invoiceTotal } from './invoice.js';
import { checkout } from './checkout.js';
import {
  DISCOUNT_CENTS, EXPRESS_SHIPPING_CENTS, PRODUCTS, cartItems, price, read, setCart, write,
} from './store.js';

function initProduct() {
  const product = PRODUCTS.find((item) => item.id === location.pathname.split('/').pop());
  const button = document.querySelector('#add');
  const status = document.querySelector('[aria-label="Cart"]');
  button.addEventListener('click', () => {
    const items = cartItems();
    const line = items.find((item) => item.id === product.id);
    if (line) {
      line.qty += 1;
    } else {
      items.push({ id: product.id, name: product.name, price_cents: product.price_cents, qty: 1 });
    }
    setCart(items);
    const count = items.reduce((sum, item) => sum + item.qty, 0);
    status.textContent = `${count} item${count === 1 ? '' : 's'}`;
  });
}

function initCart() {
  const items = cartItems();
  const subtotal = items.reduce((sum, item) => sum + item.price_cents * item.qty, 0);
  const input = document.querySelector('#coupon');
  const listEl = document.querySelector('#items');
  const subtotalEl = document.querySelector('[aria-label="Subtotal"]');
  const discountEl = document.querySelector('[aria-label="Discount"]');
  const totalEl = document.querySelector('[aria-label="Order total"]');
  const chargeEl = document.querySelector('[aria-label="Simulated charge"]');
  const errorEl = document.querySelector('[aria-label="Coupon error"]');
  const confirmEl = document.querySelector('[aria-label="Order confirmed"]');
  const shippingEl = document.querySelector('[aria-label="Shipping"]');
  const invoiceEl = document.querySelector('[aria-label="Invoice total"]');
  const formErrorEl = document.querySelector('[aria-label="Form error"]');
  const paymentErrorEl = document.querySelector('[aria-label="Payment error"]');

  let coupon = sessionStorage.getItem('shop.coupon');
  let discount = coupon === 'SAVE20' ? Math.min(DISCOUNT_CENTS, subtotal) : 0;
  let shipping = read('shop.shipping', 0);

  const render = () => {
    listEl.replaceChildren();
    for (const item of items) {
      const row = document.createElement('li');
      row.textContent = `${item.qty} × ${item.name}`;
      listEl.append(row);
    }
    subtotalEl.textContent = price(subtotal);
    discountEl.textContent = price(-discount);
    totalEl.textContent = price(subtotal - discount);
    shippingEl.textContent = price(shipping);
    invoiceEl.textContent = price(invoiceTotal({
      subtotal_cents: subtotal,
      discount_cents: discount,
      shipping_cents: shipping,
    }));
  };
  render();

  const saved = read('shop.order', null);
  if (saved) {
    chargeEl.textContent = price(saved.charge_cents);
    confirmEl.textContent = 'Order confirmed';
  }

  document.querySelector('#apply').addEventListener('click', () => {
    const result = applyCoupon(input.value, items);
    if (!result.ok) {
      errorEl.textContent = result.error;
      return;
    }
    coupon = input.value.trim().toUpperCase();
    discount = result.discount_cents;
    sessionStorage.setItem('shop.coupon', coupon);
    errorEl.textContent = '';
    render();
  });

  document.querySelector('#express').addEventListener('click', () => {
    shipping = EXPRESS_SHIPPING_CENTS;
    write('shop.shipping', shipping);
    render();
  });

  document.querySelector('#checkout').addEventListener('click', () => {
    const result = checkout({
      name: document.querySelector('#name').value,
      items,
      coupon,
      subtotal_cents: subtotal,
      discount_cents: discount,
      shipping_cents: shipping,
      failing: document.querySelector('#fail').checked,
    });
    if (!result.ok) {
      (result.field === 'name' ? formErrorEl : paymentErrorEl).textContent = result.error;
      return;
    }
    formErrorEl.textContent = '';
    paymentErrorEl.textContent = '';
    chargeEl.textContent = price(result.order.charge_cents);
    confirmEl.textContent = 'Order confirmed';
  });
}

export { initProduct, initCart };
