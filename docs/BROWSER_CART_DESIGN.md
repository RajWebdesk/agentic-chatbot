# Design note: the shopper's own Shopify cart (browser cart)

Status: built 2026-12-21. Replaces, for Shopify storefronts, the separate "chat cart" made through the Storefront API.

## The problem

The theme's cart icon and cart page use a cart tied to the visitor's browser cookie on the store's own domain. The backend
used to create a different cart through the Storefront API and keep its id against the chat session. The checkout link opened
that other cart, `get_cart` said "empty" for a shopper who already had items, and the cart icon never changed.

## The idea

The widget runs on the store's own website, so it can call Shopify's built-in cart endpoints with the visitor's own cookie:
`GET /cart.js`, `POST /cart/add.js`, `POST /cart/change.js`. The backend cannot (it is a different origin and has no cookie).
So the BROWSER does the cart work and the backend only decides what to do:

1. **Read.** Before each message the widget reads `/cart.js` and sends a small snapshot with the message (`browser_cart`).
2. **`get_cart`** answers from that snapshot (what the shopper's cart holds as of their last message).
3. **`change_cart`** no longer calls Shopify. It checks the request and queues operations (`add` a variant, `change` a line's
   quantity, `remove` = quantity 0). The chat response carries them as `cart_ops`.
4. **Do.** After showing the reply, the widget runs the operations against the store's own cart and shows a status line
   ("Added to your cart" with View cart and Checkout links, or the store's error such as "sold out").

## Rules and limits

- Only used when the project's store is Shopify AND the request carries a snapshot. Otherwise (other platforms, a page
  that is not a Shopify storefront, `/cart.js` unreadable) the old server-side cart is used, unchanged.
- The snapshot is untrusted data from the browser. It has a strict schema (no extra fields, at most 50 lines, text and number
  limits). It only shows the visitor their own cart; it cannot reach another visitor's data or another project. Prices in it
  are the store's own `/cart.js` values.
- `cart_ops` are made by the backend from validated tool arguments, never by the AI's free text, and are not saved to the
  conversation: reloading a conversation never re-runs them. At most 10 per reply.
- The store itself is the judge of stock and limits: `/cart/add.js` refuses a sold-out or unknown variant and the widget
  shows that message. The backend cannot know the outcome in the same turn, so the assistant is told to say it is adding the
  item, not to claim the final cart, and the next message's snapshot shows the truth.
- No checkout link comes from the browser data (a visitor could put anything in it). The widget draws its own View cart and
  Checkout links on the store's own origin (`/cart`, `/checkout`).
- Nothing here takes payment; checkout stays on the store's page.

## Not covered

- Themes that keep cart state in JavaScript may not refresh the cart icon until the page reloads or the cart drawer opens.
- Real-theme behaviour is only checked on the owner's dev store preview; the repository also has a simulated store page
  (`demo-sites/site-a/shopify-cart-demo.html`) for repeatable checks.
