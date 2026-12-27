// Synthetic shop data and browser storage helpers. No backend, no real payment.

export const PRODUCTS = [
  { id: 'canvas-tote', name: 'Canvas tote', price_cents: 10000 },
  { id: 'notebook', name: 'Field notebook', price_cents: 2500 },
];

export const COUPON_CODE = 'SAVE20';
export const COUPON_PRODUCT = 'canvas-tote';
export const DISCOUNT_CENTS = 2000;
export const EXPRESS_SHIPPING_CENTS = 500;

export const USERS = [
  { id: 'u-alice', email: 'alice@example.test', password: 'alicepass', name: 'Alice Example' },
  { id: 'u-bob', email: 'bob@example.test', password: 'bobpass', name: 'Bob Example' },
];

export const SEED_ORDERS = [
  { id: 'O-1001', user_id: 'u-alice', name: 'Alice Example', total_cents: 8000 },
  { id: 'O-1002', user_id: 'u-bob', name: 'Bob Example', total_cents: 2500 },
];

export const price = (cents) => (cents < 0 ? '-$' : '$') + (Math.abs(cents) / 100).toFixed(2);

export const read = (key, fallback) => {
  try {
    return JSON.parse(sessionStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
};

export const write = (key, value) => sessionStorage.setItem(key, JSON.stringify(value));

const readLocal = (key, fallback) => {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
};

export const cartItems = () => read('shop.cart', { items: [] }).items;
export const setCart = (items) => write('shop.cart', { items });

export const users = () => [...USERS, ...readLocal('shop.users', [])];

export const findUser = (email) =>
  users().find((user) => user.email === String(email).trim().toLowerCase()) || null;

export const savePassword = (userId, password) => {
  const overrides = readLocal('shop.users', []);
  const current = users().find((user) => user.id === userId);
  const next = [...overrides.filter((user) => user.id !== userId), { ...current, password }];
  localStorage.setItem('shop.users', JSON.stringify(next));
};

export const sessionUser = () => {
  const session = read('shop.session', null);
  return session ? users().find((user) => user.id === session.user_id) || null : null;
};

export const signIn = (user) => write('shop.session', { user_id: user.id });
export const signOut = () => sessionStorage.removeItem('shop.session');
