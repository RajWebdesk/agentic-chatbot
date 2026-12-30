import type { Visitor } from "../../../../../lib/dashboardApi";

// Who a chat belongs to: the same code means the same browser. An order is shown only when the visitor gave its number
// together with the matching email or phone.
export default function VisitorLabel({ visitor }: { visitor: Visitor }) {
  const orders = visitor.verified_orders ?? [];
  if (!visitor.visitor_code) return null;
  return (
    <small className="visitor">
      <span>Visitor {visitor.visitor_code}</span>
      {orders.length > 0 && (
        <span>
          Verified {orders.length === 1 ? "order" : "orders"} {orders.map((number) => `#${number.replace(/^#/, "")}`).join(", ")}
        </span>
      )}
    </small>
  );
}
