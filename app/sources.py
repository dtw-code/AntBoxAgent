"""Where each rule is written down, as "Document § Section".

A test checks that every label here is a real section in `data/policies/`.
"""

STANDARD_WINDOW = "Refund Policy § 1. Standard return window"
TIER_WINDOW = "Account Tier Rules § 1. Windows by account tier"
ELECTRONICS_WINDOW = "Electronics § 1. Electronics return window"
FEE = "Restocking Fee § 1. When the fee begins"
FEE_EXEMPTION = "Restocking Fee § 2. Fee exemptions"
ADDENDUM = "Addendum 2026-12-01 § 1. Rate for deliveries from 2026-12-01"
EU_WAIVER = "Regional Exceptions § 1. EU fee waiver"
FINAL_SALE = "Final Sale and Precedence § 1. Final-sale exception"
DEFECT = "Warranty and Defects § 1. Verified-defect remedy"
CANCELLATION = "Shipping and SLA § 1. Cancellation before delivery"
HIGH_VALUE = "Fraud Escalation § 1. High-value orders"
REFUND_HISTORY = "Fraud Escalation § 2. Recent refund history"
DUPLICATE = "Fraud Escalation § 3. Duplicate refunds"

ALL = tuple(value for name, value in dict(globals()).items() if name.isupper())


def cite(claim: str, source: str) -> str:
    return f"{claim} [{source}]"
