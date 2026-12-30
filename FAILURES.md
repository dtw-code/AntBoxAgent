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

## An off-topic message replayed the previous refund

**Found by:** manual testing on the live setup, 30 Dec.

**Symptom:** after `Please refund ORD-9209`, the message "tell me about the
meaning of life and death" was badged REFUND, escalated ORD-9209 with the
reason "can be refunded", and offered "Review and approve".

**Cause:** the LangGraph checkpointer keeps the whole state between turns, and
the verdict, proposal and notes warning were never cleared. The trace also
grew with every message.

**Fix:** `understand` clears the per-message fields; only `order_id` is
remembered. `run_turn` returns this message's trace only, and an escalation
names an order only if this message was judged against it.
Two tests in `tests/test_graph.py`.

---

## 6. An opening line spent a colleague's time

**Found:** Wed 30 Dec, driving the live UI by hand while checking the new
"New chat" button. Not by a test — every test and eval was green.

**What was wrong:** typing "I have a problem with ORD-9001", about the most
ordinary way a support conversation starts, produced *"I am not able to settle
this one myself, so I have passed it to a colleague."* and wrote an escalation
row. The live model classified the message as `other`, which is defensible —
it genuinely does not say what the customer wants — and the graph escalated
everything it could not place.

**Why the tests missed it:** the eval `id-remembered-across-turns` uses that
exact sentence, and passes. The stub classifier is more generous than the real
model, so the case was scripted as `refund_request` and the live `other` path
was never exercised. The stub being kinder than reality is its own small
lesson about offline evals.

**Fix:** when a message names an order but the intent is unclear, the agent
asks what the customer wants instead of escalating. Escalation is still what
happens when there is nothing to go on. `app/graph.py:clarify_node`.

**The fix was too broad at first,** and an existing test caught it: the order
ID was being read from conversation memory, so an off-topic message *after* a
proposal would drag the previous order into it ("I can see ORD-9209. What
would you like to do about it?" in reply to a question about the meaning of
life). The rule now applies only when the ID appears in the message in front
of it. `order_id_in_message` in the graph state.

**Lesson:** a green suite said nothing about the first thing a real user
would type, because the fixture was written by someone who already knew the
answer. Five minutes of using it found what 98 tests did not.

---

## 7. A rate limit reached the customer as a 500

**Found:** Wed 30 Dec, while re-recording latency figures. OpenRouter's free
daily request allowance ran out mid-run.

**What was wrong:** `httpx`'s `raise_for_status()` turned the 429 into an
exception that nothing caught. It travelled up through the graph node, out of
`/chat`, and became an HTTP 500 with a stack trace. Every careful thing the
agent does — propose rather than pay, admit ignorance, flag injected text —
was irrelevant, because the request never finished. Anyone demonstrating this
after the daily allowance ran out would have shown a crash.

**A second fault in the same place:** `_call_validated` retries once. On a 429
that retry fired immediately, spending another request against an allowance
that had just been refused, and failing for the same reason.

**Fix:** `ModelUnavailable`, a subclass of `ModelOutputError` so existing
handling still catches it, raised for any HTTP or transport error and
deliberately *not* retried. The graph now distinguishes "I could not reach the
model" from "I do not know", and says so: *"I am having trouble reaching the
system that reads your message... please do try again in a few minutes."* The
escalation records the status code. `app/llm.py`, `app/graph.py:escalate_node`.

**Why no test caught it:** every fake model in the suite either answered or
returned bad JSON. None of them failed to answer at all. There are now three
tests for that, including one asserting `/chat` returns 200 rather than 500.

**Lesson:** the suite covered the model being wrong and never covered the
model being absent. Outages are not an edge case for a free tier; they are
Thursday.

## 8. The chaos switch could be ticked but never unticked

**Found:** Wed 30 Dec, while rebuilding the UI chat-first. Unticking Chaos put
the tick straight back, and the switch could not be turned off at all.

**What was wrong:** chaos is server state — `Container.set_chaos` — but it had
no endpoint of its own. The only way to change it was the optional `chaos`
field on `POST /actions/{id}/approve`, so the switch only did anything at the
moment a refund was approved. Meanwhile the UI calls `GET /data` after every
turn and did `$("chaos").checked = data.chaos_enabled`, so a click was
overwritten by the next refresh, usually within a second.

**Why it looked like something worse:** the free-tier allowance had also run
out that day (defect 7), so every reply was "I am having trouble reaching the
system that reads your message". The two have nothing to do with each other —
chaos only gates `execute_refund` for ORD-9001 and ORD-9002, and never touches
the model path — but a switch that will not move next to an error that will
not clear reads as one fault.

**Fix:** `POST /chaos {"enabled": bool}`; the checkbox sends on change and
takes the server's answer back. `refresh()` skips the assignment while a
change of its own is in flight, so the box cannot snap back under the cursor.
`app/api.py`, `static/app.js`.

**Why no test caught it:** the API tests set chaos through the `build()`
helper, which writes the flag directly onto the fake refund service. No test
ever changed it the way the UI did. Two tests now do, one of them checking
that switching it off actually stops ORD-9001 failing rather than only
changing what `/data` reports.

**Lesson:** a control whose only transport is a side field on an unrelated
request is not wired up. Server state needs a way to be set that names it.

## 9. The configured model stopped answering at all

**Found:** on the live run after the trace and metrics work, 30 December.

**What happened:** every message came back as "I am having trouble reaching the
system that reads your message". `nvidia/nemotron-3.5-super-vl:free` accepted
the request and then never responded — a 45-second read timeout on every call,
not a 429 and not an auth failure. The key was fine (`GET /api/v1/key` answered
200) and the model was still listed as available. Its sibling
`nvidia/nemotron-3.5-lightning:free` answered the same request in 1.0s.

**Why it was not a bug:** nothing had to be fixed in the agent. Defect 7's
handling covered it exactly — `ModelUnavailable`, a reply that says the system
could not be reached, an escalation written, and no guessed verdict. The trace
recorded `understand` failing with the reason and 45,300ms against it, which is
how the cause was found at all. The only change was `OPENROUTER_MODEL` in
`.env`.

**Lesson:** "the model is down" has more than one shape. A rate limit announces
itself with a status code; a model that hangs looks exactly like a network
fault, and only per-step timing in the trace tells them apart. Worth having a
second model slug known to work before a demo, since the config is one line.
