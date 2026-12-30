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

**Confirmed against the real model:** on the first live run, OpenRouter's
model classified "it is ORD-9209" as `other`, exactly as the stub had. The
bug was in the input the graph supplied, not in either model's judgement.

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

---

## 4. The refund breakdown shown to a human did not add up

**Found:** Wed 30 Dec, first live run through the real database.

**What was wrong:** the proposal read

```
Item: INR 1079.10
Restocking fee: -INR 119.90 (10%)
Total: INR 1079.10
```

The item line was printing `item_refund`, which is already net of the fee, so
the fee appeared to be subtracted and then not subtracted. The *total* was
correct and the amount written to `pending_actions` was correct, so no refund
was ever for the wrong sum. What was wrong was the explanation — on the one
screen whose entire purpose is for a person to check the arithmetic before
approving it.

**Why it survived:** the tests asserted the total, and asserted that the fee
line appeared. None asserted that the lines were consistent *with each other*.
The same fault was in the approval dialog, and I had looked straight at it in
a browser screenshot without noticing.

**Fix:** `Eligibility` now carries `item_amount`, the gross, alongside
`item_refund`, the net. Both the reply and the dialog show the gross.
`app/rules.py`, `app/graph.py`, `static/app.js`. Two new tests assert that
item − fee + shipping equals the total on every refund path, and that the
numbers in the reply text subtract correctly.

**Lesson:** a correct number and a believable explanation are separate
properties, and only one of them was being tested.

---

## 5. A policy question took 46 seconds

**Found:** Wed 30 Dec, measuring the first live run. p95 was 26.7s, and the
worst single call was 46s.

**What was wrong:** nothing was broken. The configured model
(`nvidia/nemotron-3.5-super-vl:free`) is a reasoning model and was spending
~1,700 output tokens thinking before producing a four-line answer. Timing the
stages showed where it went: `understand` 2.3s, embed 0.6s, search 0.4s,
answer **46s**.

**Fix:** `reasoning: {"enabled": false}` on the OpenRouter request. Both of
this agent's model tasks are narrow — classify an intent, word an answer from
sections it was handed — and every decision that matters is made in code, so
the reasoning bought nothing. Measured after: `understand` 0.8s, answer 1.8s,
a policy question end to end 3.5s against 26.7s before. The answer and its
citations were unchanged.

**What did not work:** capping `max_tokens` at 600. The cap landed in the
middle of the reasoning, so the JSON never arrived and the reply was invalid.
It is the wrong lever: it truncates the output rather than preventing it.

**Lesson:** the slow part was not the part I would have guessed, and one
measurement replaced a day of guessing. Free models are free in money, not in
time.
