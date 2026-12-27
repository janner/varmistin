# Varmistin demo shop

Synthetic demo storefront (Astro 7) used as the target app for the Varmistin QA runner and its
benchmark. All data is hard-coded: there is **no backend, no real payment and no real customer
data**. Cart, session, orders and password changes live in `sessionStorage`/`localStorage`; the
only server endpoint is a static `/api/order.json` used by the HTTP driver.
Astro is pinned to 7.5.3; `npm audit` still reports transitive advisories in svgo/domutils
that have no non-breaking fix. The demo binds to 127.0.0.1 only and handles synthetic data.

## Install & run

```bash
cd demo/shop
npm install
npm run dev -- --host 127.0.0.1 --port 4321
```

Open http://127.0.0.1:4321/. `npm run build` produces a static `dist/`.

## Test accounts

| Email | Password | Orders |
|---|---|---|
| `alice@example.test` | `alicepass` | `O-1001` ($80.00) |
| `bob@example.test` | `bobpass` | `O-1002` ($25.00) |

## Pages

- `/` — product list (Canvas tote $100.00, Field notebook $25.00).
- `/product/canvas-tote` and `/product/notebook` — "Add to cart" appends to
  `sessionStorage['shop.cart']`; a second click increments the quantity.
- `/cart` — items, subtotal, coupon `SAVE20` ($20.00 off on the tote only), express shipping
  ($5.00), invoice total, full name, checkout. "Complete checkout" writes
  `sessionStorage['shop.order']`; a checked "Simulate failing payment" makes the payment fail.
- `/order` — confirmation rendered from the saved order.
- `/login`, `/account` (password change invalidates the session), `/orders` (only the signed-in
  user's orders).
- `/api/order.json` — static endpoint: 400 with an error object, never 200 with a body a client
  cannot parse.

## Known-bug patches

Twelve patches, one seeded bug each, one file each. Every patch is a unified diff against the
clean tree. Apply and revert from the repo root:

```bash
git apply demo/shop/patches/charge-100.patch         # apply
git apply -R demo/shop/patches/charge-100.patch      # revert
```

| Patch | Symptom |
|---|---|
| `charge-100.patch` | Order total `$80.00`, Simulated charge `$100.00` (charge ignores the discount). |
| `reload-loses-discount.patch` | Discount `-$20.00` right after applying, `$0.00` after F5 on `/cart`. |
| `coupon-case.patch` | `SAVE20` is rejected, `save20` is accepted. |
| `coupon-eligibility.patch` | `SAVE20` applies to a notebook-only cart. |
| `cart-quantity.patch` | Adding the same product twice keeps quantity 1 / total `$100.00`. |
| `orders-authorization.patch` | Signed in as Alice, `/orders` also lists Bob's `O-1002` ("2 orders"). |
| `session-after-password-change.patch` | After a password change the account page still says "Signed in". |
| `api-invalid-json.patch` | `/api/order.json` answers 200 with a body that is not valid JSON. |
| `confirmation-price.patch` | `/order` shows `$100.00` while the stored order total is `$80.00`. |
| `empty-name-validation.patch` | Checkout succeeds with an empty full name. |
| `shipping-invoice.patch` | Invoice total ignores the `$5.00` express shipping. |
| `payment-error-hidden.patch` | A failing payment shows no error and confirms the order. |

Never leave a patch applied when snapshotting the clean tree. The benchmark
(`benchmark/README.md`) applies them one at a time.
