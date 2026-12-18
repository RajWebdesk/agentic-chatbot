"use client";

import { useState } from "react";
import type { ProjectSettings } from "../../../../lib/dashboardApi";

// The merchant's opt-in for the assistant's order and cart tools (Phase 9, D-085). Both start OFF. Turning one on only makes
// the tool available: order lookup also needs the store's order-reading token, and carts need a store that supports them.
// The backend refuses changes from staff; the disabled boxes here only hide what they could not use.
export default function AbilitiesSection({
  settings,
  editable,
  onSave,
}: {
  settings: ProjectSettings;
  editable: boolean;
  onSave: (changes: { enable_order_tools?: boolean; enable_cart_tools?: boolean }) => Promise<void>;
}) {
  const [orders, setOrders] = useState(settings.enable_order_tools);
  const [carts, setCarts] = useState(settings.enable_cart_tools);
  const [saving, setSaving] = useState(false);
  const changed = orders !== settings.enable_order_tools || carts !== settings.enable_cart_tools;

  async function save() {
    const changes: { enable_order_tools?: boolean; enable_cart_tools?: boolean } = {};
    if (orders !== settings.enable_order_tools) changes.enable_order_tools = orders;
    if (carts !== settings.enable_cart_tools) changes.enable_cart_tools = carts;
    setSaving(true);
    await onSave(changes);
    setSaving(false);
  }

  return (
    <div style={{ display: "grid", gap: "0.75rem", maxWidth: "40rem" }}>
      <label style={{ display: "grid", gap: "0.25rem" }}>
        <span>
          <input type="checkbox" checked={orders} disabled={!editable} onChange={(event) => setOrders(event.target.checked)} /> Order
          status, tracking and return requests
        </span>
        <small>
          Customers can ask where an order is after giving the order number and the email or phone on it, and can ask for a
          return. Return requests only reach your team to review; the assistant never refunds or approves. Needs the store&apos;s
          order-reading token as well.
        </small>
      </label>
      <label style={{ display: "grid", gap: "0.25rem" }}>
        <span>
          <input type="checkbox" checked={carts} disabled={!editable} onChange={(event) => setCarts(event.target.checked)} /> Shopping
          cart
        </span>
        <small>
          The assistant can add, change and remove items in the customer&apos;s cart and give the store&apos;s own checkout link.
          It never takes payment.
        </small>
      </label>
      {editable && (
        <div>
          <button type="button" disabled={!changed || saving} onClick={() => void save()}>
            {saving ? "Saving…" : "Save abilities"}
          </button>
        </div>
      )}
    </div>
  );
}
