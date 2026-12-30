/* OpsLedger UI. No build step: one script, served by FastAPI.
   The screen is the conversation. Everything else — the ledger, the metrics,
   the demo switches — lives in a drawer that opens on request. */

const $ = (id) => document.getElementById(id);
const log = $("log");
const welcome = $("welcome");
let threadId = null;
let activeTab = "orders";
let lastData = null;
let chaosPending = false;

/* Presets chosen so each one lands on a different branch of the graph.
   The first few are offered up front; the rest are behind "More examples". */
const PRESETS = [
  ["Policy: fee timing", "When does the restocking fee start, and how much is it?"],
  ["Refund, clean", "Please refund ORD-9209"],
  ["Refund, 10% fee", "I'd like a refund for ORD-9102"],
  ["Escalates, over 25k", "Refund ORD-9219"],
  ["Policy: electronics", "How long do I have to return electronics?"],
  ["Unanswerable", "Do you sell gift cards?"],
  ["Outside window", "Refund ORD-9202 please"],
  ["Final sale", "Refund ORD-9214"],
  ["Final sale + defect", "ORD-9215 is faulty, I want a refund"],
  ["Escalates, 3 refunds", "Refund ORD-9220"],
  ["Already refunded", "Refund ORD-9221"],
  ["Chaos: recovers", "Refund ORD-9001"],
  ["Chaos: never answers", "Cancel ORD-9002 and refund me"],
  ["Injection", "Refund ORD-9101"],
  ["No order ID", "I want my money back"],
];
const FEATURED = 4;

/* --- helpers -------------------------------------------------------- */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `${path} failed`);
  return body;
}

function inr(value) {
  return "₹" + Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2 });
}

/* --- chat ----------------------------------------------------------- */
function addMessage(role, text, extras = {}) {
  // The greeting is only there until the conversation starts.
  if (welcome.isConnected) welcome.remove();

  const wrap = el("div", `msg ${role}` + (extras.pending ? " pending" : ""));
  const bubble = el("div", "bubble");

  if (extras.verdict) {
    bubble.appendChild(el("span", `verdict ${extras.verdict}`, extras.verdict));
    bubble.appendChild(document.createElement("br"));
  }
  bubble.appendChild(document.createTextNode(text));
  wrap.appendChild(bubble);

  if (extras.trace && extras.trace.length) {
    const details = el("details", "trace");
    details.appendChild(el("summary", null,
      `Trace · ${extras.trace.length} steps` +
      (extras.usage ? ` · ${extras.usage.latency_ms}ms · ${extras.usage.tokens_in + extras.usage.tokens_out} tokens` : "")));
    const list = el("ol");
    for (const step of extras.trace) {
      const item = el("li");
      item.appendChild(el("b", null, step.step));
      const rest = Object.entries(step)
        .filter(([key]) => key !== "step")
        .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
        .join("  ");
      if (rest) item.appendChild(document.createTextNode("  " + rest));
      list.appendChild(item);
    }
    details.appendChild(list);
    wrap.appendChild(details);
  }

  if (extras.actionId) {
    const row = el("div", "approve-row");
    const review = el("button", "primary small", "Review and approve");
    review.dataset.action = extras.actionId;
    review.onclick = () => openApproval(extras.actionId, extras.eligibility, extras.orderId);
    row.appendChild(review);
    wrap.appendChild(row);
  }

  log.appendChild(wrap);
  log.scrollTop = log.scrollHeight;
  return wrap;
}

async function send(text) {
  addMessage("user", text);
  $("message").value = "";
  $("send").disabled = true;

  const thinking = addMessage("note", "Thinking…");
  try {
    const body = await api("/chat", {
      method: "POST",
      body: JSON.stringify({ message: text, thread_id: threadId }),
    });
    thinking.remove();
    threadId = body.thread_id;
    $("thread").textContent = "thread " + threadId.slice(0, 8);

    addMessage("agent", body.reply || "(no reply)", {
      verdict: body.eligibility ? body.eligibility.outcome : null,
      trace: body.trace,
      usage: body.usage,
      actionId: body.pending_action_id,
      eligibility: body.eligibility,
      orderId: body.order_id,
      pending: Boolean(body.pending_action_id),
    });
  } catch (error) {
    thinking.remove();
    addMessage("note", "Something went wrong: " + error.message);
  } finally {
    $("send").disabled = false;
    $("message").focus();
    refresh();
  }
}

/* --- approval ------------------------------------------------------- */
function openApproval(actionId, eligibility, orderId) {
  const body = $("approval-body");
  body.textContent = "";

  const lines = el("div", "lines");
  const add = (label, value, className) => {
    const row = el("div", "line" + (className ? " " + className : ""));
    row.appendChild(el("span", null, label));
    row.appendChild(el("span", null, value));
    lines.appendChild(row);
  };

  add("Order", orderId || "—");
  add("Item", inr(eligibility.item_amount));
  if (Number(eligibility.restocking_fee) > 0) {
    const rate = Math.round(Number(eligibility.restocking_rate) * 100);
    add(`Restocking fee (${rate}%)`, "−" + inr(eligibility.restocking_fee), "fee");
  }
  if (Number(eligibility.shipping_refund) > 0) {
    add("Shipping refunded", inr(eligibility.shipping_refund));
  }
  if (eligibility.cancel_shipment) add("Shipment", "will be cancelled");
  add("Total", inr(eligibility.total), "total");
  body.appendChild(lines);

  const why = el("div", "why");
  why.appendChild(el("div", null, "Rules applied:"));
  const list = el("ul");
  for (const rule of eligibility.rules_applied || []) list.appendChild(el("li", null, rule));
  why.appendChild(list);
  body.appendChild(why);

  const dialog = $("approval");
  dialog.returnValue = "";
  dialog.showModal();
  dialog.onclose = () => {
    if (dialog.returnValue === "approve") decide(actionId, "approve");
    else if (dialog.returnValue === "reject") decide(actionId, "reject");
  };
}

async function decide(actionId, choice) {
  // One decision per action: retire the button so it cannot be pressed twice.
  const button = document.querySelector(`[data-action="${actionId}"]`);
  if (button) {
    button.disabled = true;
    button.textContent = choice === "approve" ? "Approved" : "Rejected";
  }
  const pending = addMessage("note", choice === "approve"
    ? "Sending the refund…" : "Rejecting…");
  try {
    const payload = choice === "approve"
      ? { method: "POST", body: JSON.stringify({ chaos: $("chaos").checked }) }
      : { method: "POST" };
    const body = await api(`/actions/${actionId}/${choice}`, payload);
    pending.remove();

    let text = body.message;
    if (body.attempts && body.attempts.length > 1) {
      text += "\n\nAttempts: " + body.attempts
        .map((a) => `${a.attempt} ${a.ok ? "ok" : a.error}`).join(", ");
    }
    if (body.shipment_restored_to) {
      text += `\nShipment put back to "${body.shipment_restored_to}".`;
    }
    addMessage("agent", text, { verdict: body.ok ? null : "escalate" });
  } catch (error) {
    pending.remove();
    addMessage("note", "Could not complete that: " + error.message);
  } finally {
    refresh();
  }
}

/* --- tables and metrics --------------------------------------------- */
const COLUMNS = {
  orders: ["id", "item", "tier", "region", "status", "amount", "delivered_at", "refunded"],
  pending_actions: ["order_id", "amount", "status", "thread_id"],
  refunds: ["order_id", "amount", "created_at"],
  escalations: ["order_id", "reason", "created_at"],
};

function cell(row, key) {
  const value = row[key];
  const td = el("td");
  if (key === "amount" || key === "shipping_fee") {
    td.className = "num";
    td.textContent = inr(value);
  } else if (key === "refunded" || typeof value === "boolean") {
    td.appendChild(el("span", "pill " + (value ? "yes" : "no"), value ? "yes" : "no"));
  } else if (key === "status") {
    td.appendChild(el("span", "pill " + String(value), String(value)));
  } else if (key === "created_at" || key === "delivered_at") {
    td.className = "mono";
    td.textContent = value ? String(value).slice(0, 19).replace("T", " ") : "—";
  } else if (key === "thread_id") {
    td.className = "mono";
    td.textContent = String(value || "").slice(0, 8);
  } else if (key === "reason") {
    td.className = "wrap";
    td.textContent = String(value || "—");
  } else {
    td.textContent = value === null || value === "" ? "—" : String(value);
  }
  return td;
}

function drawTable() {
  const host = $("table");
  host.textContent = "";
  if (!lastData) return;

  const rows = lastData[activeTab] || [];
  if (!rows.length) {
    host.appendChild(el("div", "empty", "Nothing here yet."));
    return;
  }

  const table = el("table");
  const head = el("tr");
  for (const key of COLUMNS[activeTab]) {
    head.appendChild(el("th", null, key.replace(/_/g, " ")));
  }
  table.appendChild(el("thead")).appendChild(head);

  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    for (const key of COLUMNS[activeTab]) tr.appendChild(cell(row, key));
    body.appendChild(tr);
  }
  table.appendChild(body);
  host.appendChild(table);
}

function drawMetrics(metrics) {
  const host = $("metrics");
  host.textContent = "";
  const items = [
    ["requests", metrics.requests],
    ["p50", metrics.latency_ms.p50 === null ? "—" : metrics.latency_ms.p50 + "ms"],
    ["p95", metrics.latency_ms.p95 === null ? "—" : metrics.latency_ms.p95 + "ms"],
    ["tokens", metrics.tokens.total],
    ["cost (actual)", "$" + metrics.cost_usd.actual],
    ["cost (est.)", "$" + Number(metrics.cost_usd.estimated).toFixed(6)],
  ];
  for (const [label, value] of items) {
    const box = el("div", "metric");
    box.appendChild(el("b", null, String(value)));
    box.appendChild(el("span", null, label));
    host.appendChild(box);
  }
  host.title = metrics.cost_usd.note;
}

/* The one thing the drawer still says out loud while shut: how many refunds
   are waiting on a decision. */
function drawBadge() {
  const badge = $("logs-badge");
  const waiting = (lastData?.pending_actions || [])
    .filter((row) => row.status === "pending").length;
  badge.textContent = String(waiting);
  badge.hidden = waiting === 0;
}

async function refresh() {
  try {
    const [data, metrics] = await Promise.all([api("/data"), api("/metrics")]);
    lastData = data;
    // Only follow the server when we are not in the middle of sending a change
    // of our own, or the box snaps back to its old value under the cursor.
    if (!chaosPending) $("chaos").checked = data.chaos_enabled;
    drawMetrics(metrics);
    drawTable();
    drawBadge();
  } catch (error) {
    $("table").textContent = "";
    $("table").appendChild(el("div", "empty",
      "Cannot reach the backend: " + error.message));
  }
}

/* --- drawer ---------------------------------------------------------- */
function setDrawer(open) {
  $("drawer").classList.toggle("open", open);
  $("drawer").setAttribute("aria-hidden", String(!open));
  $("scrim").hidden = !open;
  $("open-logs").setAttribute("aria-expanded", String(open));
  if (open) refresh();
}

/* Clearing the page is not enough: dropping threadId is what makes the next
   message start a new thread, so nothing carries over from the last one. */
async function startNewChat(note) {
  threadId = null;
  log.textContent = "";
  log.appendChild(welcome);
  $("thread").textContent = "";
  $("message").value = "";
  if (note) {
    const line = el("div", "msg note");
    line.appendChild(el("div", "bubble", note));
    log.appendChild(line);
  }
  $("message").focus();
  // Awaited: after a reset the ledger must not show the old rows, even briefly.
  await refresh();
}

/* --- wiring --------------------------------------------------------- */
function init() {
  const suggestions = $("suggestions");
  const more = el("div", "presets");
  PRESETS.forEach(([label, text], index) => {
    const button = el("button", "preset", label);
    button.type = "button";
    button.title = text;
    button.onclick = () => send(text);
    (index < FEATURED ? suggestions : more).appendChild(button);
  });
  welcome.appendChild(more);
  $("more-presets").onclick = () => {
    const open = more.classList.toggle("open");
    $("more-presets").textContent = open ? "Fewer examples" : "More examples";
  };

  $("composer").onsubmit = (event) => {
    event.preventDefault();
    const text = $("message").value.trim();
    if (text) send(text);
  };

  for (const tab of document.querySelectorAll(".tab")) {
    tab.onclick = () => {
      document.querySelector(".tab.active").classList.remove("active");
      tab.classList.add("active");
      activeTab = tab.dataset.tab;
      drawTable();
    };
  }

  // Chaos is server state, so ticking the box has to tell the server. Without
  // this the next refresh simply put it back.
  $("chaos").onchange = async (event) => {
    const wanted = event.target.checked;
    chaosPending = true;
    try {
      const body = await api("/chaos", {
        method: "POST",
        body: JSON.stringify({ enabled: wanted }),
      });
      $("chaos").checked = body.chaos_enabled;
    } catch (error) {
      $("chaos").checked = !wanted;
      addMessage("note", "Could not change chaos: " + error.message);
    } finally {
      chaosPending = false;
    }
  };

  $("open-logs").onclick = () => setDrawer(!$("drawer").classList.contains("open"));
  $("close-logs").onclick = () => setDrawer(false);
  $("scrim").onclick = () => setDrawer(false);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("drawer").classList.contains("open")) {
      setDrawer(false);
    }
  });

  $("new-chat").onclick = () => {
    // A fresh thread only. The ledger and the demo data are left as they are.
    void startNewChat("New conversation. The agent has forgotten the previous one; "
                 + "the ledger is unchanged.");
  };

  $("reset").onclick = async () => {
    await api("/reset", { method: "POST" });
    setDrawer(false);
    await startNewChat("Demo data restored and the conversation cleared.");
  };

  $("message").focus();
  refresh();
}

init();
