import { price, SEED_ORDERS, sessionUser } from './store.js';

const user = sessionUser();
const list = document.querySelector('#orders');
const status = document.querySelector('[aria-label="Orders shown"]');

// Only the signed-in user's orders may be listed (design 15 §1, bug family 6).
const orders = SEED_ORDERS.filter((order) => order.user_id === user?.id);

status.textContent = orders.length === 1 ? '1 order' : `${orders.length} orders`;
for (const order of orders) {
  const row = document.createElement('li');
  row.textContent = `${order.id} ${order.name} ${price(order.total_cents)}`;
  list.append(row);
}
