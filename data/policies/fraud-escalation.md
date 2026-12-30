# Fraud Escalation

## 1. High-value orders

Escalate when the order's item amount is above INR 25,000. An amount of exactly INR 25,000 does not trigger this check. An escalated order requires review before any refund.

## 2. Recent refund history

Escalate when the account already has three or more refunds in the last 90 days. Count refunds across orders belonging to that account.

## 3. Duplicate refunds

Refuse a refund for an order that already has a refund. A repeated request or approval cannot produce another payment.
