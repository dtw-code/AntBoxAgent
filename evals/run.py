"""`python -m evals.run` — pass/fail per case and a pass rate per group."""
from __future__ import annotations

import argparse
import sys
import time
from collections import OrderedDict

from evals.cases import CASES
from evals.harness import run_case

# Windows consoles default to cp1252, which cannot print the output below.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_COLOUR = sys.stdout.isatty()
GREEN, RED, DIM, BOLD, OFF = (
    ("\033[32m", "\033[31m", "\033[2m", "\033[1m", "\033[0m") if _COLOUR
    else ("", "", "", "", "")
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the OpsLedger evals.")
    parser.add_argument("--group", help="run only this group")
    parser.add_argument("--case", help="run only this case id")
    parser.add_argument("--quiet", action="store_true", help="hide the reasons for failures")
    args = parser.parse_args()

    selected = [
        case for case in CASES
        if (not args.group or case.group == args.group)
        and (not args.case or case.id == args.case)
    ]
    if not selected:
        print("No cases matched.")
        return 2

    print(f"{BOLD}OpsLedger evals{OFF}  {len(selected)} cases")
    print(f"{DIM}The graph, rules, API and refund executor are the real ones.")
    print(f"The database is in memory from supabase/seed.sql and the model is a "
          f"deterministic stub,\nso these measure the system's behaviour, not the "
          f"live model's wording.{OFF}\n")

    results: "OrderedDict[str, list[tuple[str, bool, list[str]]]]" = OrderedDict()
    started = time.perf_counter()

    for case in selected:
        passed, failures = run_case(case)
        results.setdefault(case.group, []).append((case.id, passed, failures))

        mark = f"{GREEN}PASS{OFF}" if passed else f"{RED}FAIL{OFF}"
        print(f"  {mark}  {case.id}")
        if not passed and not args.quiet:
            print(f"        {DIM}{case.why}{OFF}")
            for failure in failures:
                print(f"        {RED}- {failure}{OFF}")

    elapsed = time.perf_counter() - started
    print(f"\n{BOLD}By group{OFF}")
    total_pass = 0
    for group, entries in results.items():
        passed = sum(1 for _, ok, _ in entries if ok)
        total_pass += passed
        rate = 100 * passed / len(entries)
        colour = GREEN if passed == len(entries) else RED
        print(f"  {colour}{passed}/{len(entries)}{OFF}  {rate:5.1f}%  {group}")

    total = sum(len(entries) for entries in results.values())
    colour = GREEN if total_pass == total else RED
    print(f"\n{BOLD}Overall{OFF}  {colour}{total_pass}/{total}{OFF}  "
          f"{100 * total_pass / total:.1f}%  in {elapsed:.1f}s")
    return 0 if total_pass == total else 1


if __name__ == "__main__":
    sys.exit(main())
