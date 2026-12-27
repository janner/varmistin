import { price, read } from './store.js';

const order = read('shop.order', null);
if (order) {
  document.querySelector('[aria-label="Order confirmed"]').textContent = 'Order confirmed';
  document.querySelector('[aria-label="Order total"]').textContent = price(order.total_cents);
  document.querySelector('[aria-label="Ordered by"]').textContent = order.name;
}
