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

/* --- the trace ------------------------------------------------------- */
/* Each step says what it was handed and what it gave back, as JSON, with the
   time it took. Shut by default; the whole thing is one click away. */
function traceSummary(trace, usage) {
  const slowest = trace.reduce((a, b) => (b.ms > a.ms ? b : a), trace[0]);
  const parts = [`Trace · ${trace.length} steps`];
  if (usage) parts.push(`${usage.latency_ms}ms`);
  parts.push(`slowest: ${slowest.step} ${slowest.ms}ms`);
  return parts.join(" · ");
}

function jsonRow(label, value) {
  const row = el("div", "io");
  row.appendChild(el("span", "io-label", label));
  row.appendChild(el("span", "io-value", JSON.stringify(value, null, 1)
    .replace(/\n\s*/g, " ")));
  return row;
}

function traceBlock(trace, usage) {
  const details = el("details", "trace");
  details.appendChild(el("summary", null, traceSummary(trace, usage)));
  const list = el("ol");
  for (const step of trace) {
    const item = el("li");
    const head = el("div", "step-head");
    head.appendChild(el("b", null, step.step));
    head.appendChild(el("span", "ms", step.ms + "ms"));
    item.appendChild(head);
    if (step.input && Object.keys(step.input).length) {
      item.appendChild(jsonRow("in", step.input));
    }
    if (step.output && Object.keys(step.output).length) {
      item.appendChild(jsonRow("out", step.output));
    }
    list.appendChild(item);
  }
  details.appendChild(list);
  return details;
}

/* What this one message cost. The totals live in the drawer; this is the
   per-message figure, which is the one worth watching while demoing. */
function usageLine(usage) {
  const total = usage.tokens_in + usage.tokens_out;
  const cost = Number(usage.estimated_cost_usd);
  const line = el("div", "usage");
  const bits = [
    `${usage.latency_ms} ms`,
    `${total} tokens (${usage.tokens_in} in / ${usage.tokens_out} out)`,
    `~$${cost.toFixed(6)} est.`,
    `${usage.llm_calls} model ${usage.llm_calls === 1 ? "call" : "calls"}`,
  ];
  line.textContent = bits.join("  ·  ");
  line.title = "The model is free, so real spend is 0. The estimate prices the "
    + "same tokens at a paid model's list rate.";
  return line;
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
    wrap.appendChild(traceBlock(extras.trace, extras.usage));
  }

  // An approval has a latency but no tokens of its own: no model runs there.
  if (extras.usage && extras.usage.tokens_in !== undefined) {
    wrap.appendChild(usageLine(extras.usage));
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
    addMessage("agent", text, {
      verdict: body.ok ? null : "escalate",
      // Approval is where the retries happen, so it gets its own trace.
      trace: body.trace,
      usage: body.trace ? { latency_ms: body.latency_ms } : null,
    });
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
  const each = metrics.per_message || { tokens: {}, estimated_cost_usd: {} };
  const ms = (value) => (value === null || value === undefined ? "—" : value + "ms");
  const usd = (value) =>
    value === null || value === undefined ? "—" : "$" + Number(value).toFixed(6);
  const items = [
    ["requests", metrics.requests],
    ["latency p50", ms(metrics.latency_ms.p50)],
    ["latency p95", ms(metrics.latency_ms.p95)],
    ["tokens total", metrics.tokens.total],
    ["tokens / msg p50", each.tokens.p50 ?? "—"],
    ["tokens / msg p95", each.tokens.p95 ?? "—"],
    ["cost / msg p50", usd(each.estimated_cost_usd.p50)],
    ["cost / msg p95", usd(each.estimated_cost_usd.p95)],
    ["cost (actual)", "$" + metrics.cost_usd.actual],
    ["cost (est. total)", usd(metrics.cost_usd.estimated)],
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
