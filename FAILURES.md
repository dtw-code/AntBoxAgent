# Failures

Real defects found while building, in the order they happened. Each one is
written down the moment it is found, before it is fixed, so the post-mortem
has the facts rather than a reconstruction.

---

## 1. Token counts were shared across requests

**Found:** Wed 30 Dec, writing the API.
**How:** Not by a test. Reading `build_graph`, the `Usage` object was created
once when the graph was compiled and then closed over by every node.

**What was wrong:** one `Usage` served the whole process. Two customers
chatting at the same time would have added their tokens to the same counter,
so `/metrics` would have reported one request's cost against another's, and
every figure would have drifted upward for the life of the process. Nothing
failed loudly; the numbers would simply have been wrong.

**Why it survived:** every test ran one request at a time, so a shared counter
and a per-request counter are indistinguishable. The tests asserted that
tokens were counted, never that they were counted *separately*.

**Fix:** `Usage` moved into a `ContextVar`, set by `/chat` for the duration of
one request. `app/llm.py:active_usage`.

**Lesson:** a test that exercises one of something cannot see a bug that only
appears with two.

---

## 2. A bare order ID was treated as small talk

**Found:** Wed 30 Dec, first run of the eval suite. Case
`asks-then-accepts-the-id`, the only failure in the first 15.

**What was wrong:** the agent asks "What is the order ID?", the customer
answers "it is ORD-9209", and the agent escalated to a human instead of
refunding. `understand` saw only the latest message, with no memory of the
question it had just asked, and a bare ID on its own does not read like a
refund request. The order ID was extracted correctly; the intent was not.

**Why it mattered:** this is the most ordinary multi-turn exchange there is.
Every single-turn test passed, and the bug lived exactly in the seam between
two turns.

**Why it is not a stub artefact:** the stub classifier got it wrong, but so
would a real model given the same input, because the input genuinely does not
contain the information. The defect was in what the graph *sent*, not in what
the model *did* with it.

**Fix:** the graph now records what it asked for. `ask_for_order` sets
`awaiting = "order_id"`, and on the next turn, if an order ID is present,
code sets the intent to `refund_request` regardless of what the model said.
Deterministic, and it keeps the decision out of the model's hands.
`app/graph.py:understand_node`. Two regression tests, including one that
confirms the override does *not* fire when no question is outstanding.

**Lesson:** the evals earned their place here. Fourteen of fifteen passed
first time; the fifteenth found a bug that 94 unit tests had missed, because
unit tests were written against the pieces and the eval was written against
the conversation.

---

## 3. One refund proposal could be approved twice from the page

**Found:** Wed 30 Dec, driving the UI in a browser. Not by a test.

**What was wrong:** after approving, the "Review and approve" button stayed
live, so it could be pressed again. The money was never actually at risk —
the API returns 409 for an action that is no longer `pending`, and the unique
`order_id` and `idempotency_key` in `refunds` sit behind that — but the page
offered an action it could not honour, and a second press surfaced a raw
error instead of an explanation.

**Fix:** the button is disabled and relabelled the moment a decision is sent.
`static/app.js:decide`.

**Lesson:** the three layers of double-refund protection were all real, and
all invisible to the person using it. Being safe and looking safe are
different jobs.
