import type { Customer, Visitor } from "../../../../../lib/dashboardApi";

// The store may not let us read the name or email: the customer number is then shown.
function describe(customer: Customer) {
  return [customer.name, customer.email].filter(Boolean).join(" · ") || `Shopify customer #${customer.id}`;
}

// Who a chat belongs to: a signed-in store customer if the store said so, and always the visitor code (the same code means
// the same browser). An order is shown only when the visitor gave its number together with the matching email or phone.
export default function VisitorLabel({ visitor }: { visitor: Visitor }) {
  const orders = visitor.verified_orders ?? [];
  if (!visitor.visitor_code) return null;
  return (
    <small className="visitor">
      {visitor.customer && <strong>Signed in: {describe(visitor.customer)}</strong>}
      <span>Visitor {visitor.visitor_code}</span>
      {orders.length > 0 && (
        <span>
          Verified {orders.length === 1 ? "order" : "orders"} {orders.map((number) => `#${number.replace(/^#/, "")}`).join(", ")}
        </span>
      )}
    </small>
  );
}
