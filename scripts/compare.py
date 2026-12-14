#!/usr/bin/env python3
"""
Compare the LP optimizer's saved schedule against two simple repayment rules:
  - highest-rate-first   (avalanche)
  - smallest-balance-first (snowball)

Uses the same interest timing, budgets and horizon as the optimizer:
  I_i,t = r_i * b_i,t-1 ; b_i,t = (1+r_i)*b_i,t-1 - p_i,t ; sum_i p_i,t <= M_t ; horizon T=12.

The optimizer's numbers are read from outputs/repayment_schedule.csv (NOT re-solved).

Outputs (new files only): outputs/comparison.csv and outputs/comparison.txt
"""

import argparse
import csv
import io
import datetime

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EXAMPLES = BASE / "examples"
OUTPUTS = BASE / "outputs"

T = 12
TOL = 1e-3


def load_csv(path):
    lines = path.read_text().splitlines()
    data_lines = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    reader = csv.reader(io.StringIO("\n".join(data_lines)))
    rows = [r for r in reader if any(c.strip() for c in r)]
    return [h.strip() for h in rows[0]], rows[1:]


def parse_examples():
    _, b1 = load_csv(EXAMPLES / "debts.csv")
    _, b2 = load_csv(EXAMPLES / "monthly_rates.csv")
    _, b3 = load_csv(EXAMPLES / "monthly_budget.csv")

    debts = {row[0].strip(): float(row[2].strip()) for row in b1}
    rates = {row[0].strip(): float(row[1].strip()) for row in b2}
    budgets = {int(row[0].strip()): float(row[1].strip()) for row in b3}
    return debts, rates, budgets


def parse_schedule(path):
    header, body = load_csv(path)
    sched = {}
    for row in body:
        did = row[0].strip()
        month = int(row[1].strip())
        sched[(did, month)] = {
            "payment": float(row[2].strip()),
            "interest": float(row[3].strip()),
            "balance": float(row[4].strip()),
        }
    return sched


def optimizer_numbers(debts, sched):
    total_repayment = sum(sched[(i, t)]["payment"] for i in debts for t in range(1, T + 1))
    total_interest = sum(sched[(i, t)]["interest"] for i in debts for t in range(1, T + 1))
    payoff = None
    for t in range(1, T + 1):
        if any(sched[(i, t)]["payment"] > 1e-6 for i in debts):
            payoff = t
    cleared = all(abs(sched[(i, T)]["balance"]) <= 1e-6 for i in debts)
    return total_repayment, total_interest, payoff, cleared


def simulate(debts, rates, budgets, sort_key):
    """
    sort_key(i, pre_balance) -> sort key (ascending). pre_balance is b_i,t-1
    (balance carried into month t, before that month's interest).
    Returns (total_repayment, total_interest, payoff_month, cleared).
    """
    bal = {i: float(debts[i]) for i in debts}
    total_repayment = 0.0
    total_interest = 0.0
    payoff = None
    cleared = False

    for t in range(1, T + 1):
        open_debts = [i for i in debts if bal[i] > 1e-12]
        if not open_debts:
            cleared = True
            payoff = t - 1
            break
        pre = {i: bal[i] for i in open_debts}  # b_i,t-1 before interest
        # accrue interest (same timing as optimizer)
        for i in open_debts:
            interest = rates[i] * pre[i]
            total_interest += interest
            bal[i] = pre[i] + interest  # owed before payment
        # pay in rule order
        order = sorted(open_debts, key=lambda i: sort_key(i, pre[i]))
        remaining = budgets[t]
        for i in order:
            pay = min(remaining, bal[i])
            bal[i] -= pay
            remaining -= pay
            total_repayment += pay
        if all(bal[i] <= 1e-12 for i in debts):
            payoff = t
            cleared = True
            break

    return total_repayment, total_interest, payoff, cleared


def fmt(x):
    return f"{x:.6f}"


def main():
    global EXAMPLES, OUTPUTS
    parser = argparse.ArgumentParser(description="Compare optimizer vs simple rules")
    parser.add_argument("--examples", default=str(EXAMPLES),
                        help="directory with the three input CSVs (default: examples/)")
    parser.add_argument("--outputs", default=str(OUTPUTS),
                        help="directory with repayment_schedule.csv + summary.txt; comparison.csv/txt are written here (default: outputs/)")
    args = parser.parse_args()
    EXAMPLES = Path(args.examples)
    OUTPUTS = Path(args.outputs)

    debts, rates, budgets = parse_examples()
    sched = parse_schedule(OUTPUTS / "repayment_schedule.csv")

    opt_repay, opt_interest, opt_payoff, opt_cleared = optimizer_numbers(debts, sched)

    # ---- rules ----
    hf_repay, hf_interest, hf_payoff, hf_cleared = simulate(
        debts, rates, budgets, sort_key=lambda i, b: -rates[i]
    )
    sbf_repay, sbf_interest, sbf_payoff, sbf_cleared = simulate(
        debts, rates, budgets, sort_key=lambda i, b: b
    )

    principal = sum(debts.values())

    rows = [
        ("optimizer", opt_repay, opt_interest, opt_payoff, opt_cleared),
        ("highest_rate_first", hf_repay, hf_interest, hf_payoff, hf_cleared),
        ("smallest_balance_first", sbf_repay, sbf_interest, sbf_payoff, sbf_cleared),
    ]

    # ---- checks ----
    cstar = opt_repay
    check_hf = abs(hf_repay - cstar) <= TOL
    check_sbf = sbf_repay >= cstar - 1e-9
    bug = (hf_repay < cstar - TOL) or (sbf_repay < cstar - TOL)

    # ---- comparison.csv ----
    csv_path = OUTPUTS / "comparison.csv"
    with csv_path.open("w") as f:
        f.write("method,total_principal,total_interest,total_repayment,payoff_month,cleared_within_horizon\n")
        for method, repay, interest, payoff, cleared in rows:
            f.write(f"{method},{fmt(principal)},{fmt(interest)},{fmt(repay)},"
                    f"{payoff if payoff is not None else ''},{'yes' if cleared else 'no'}\n")

    # ---- comparison.txt ----
    lines = []
    lines.append("Debt Repayment - Optimizer vs Simple Rules")
    lines.append("========================================")
    lines.append(f"generated: {datetime.datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"horizon T = {T} ; budget = {fmt(budgets[1])} /month")
    lines.append(f"total principal = {fmt(principal)}")
    lines.append("")
    lines.append("Results")
    lines.append("-------")
    header = ["method", "total_interest", "total_repayment", "payoff_month", "cleared"]
    widths = [max(len(str(r[i])) for r in [header] + [[m, fmt(x), fmt(y), str(p), ("yes" if c else "no")] for m, x, y, p, c in rows]) for i in range(5)]
    def pad(cells):
        return "  ".join(str(c).ljust(w) for c, w in zip(cells, widths))
    lines.append(pad(header))
    lines.append("  ".join("-" * w for w in widths))
    for method, repay, interest, payoff, cleared in rows:
        lines.append(pad([method, fmt(interest), fmt(repay), str(payoff), "yes" if cleared else "no"]))
    lines.append("")
    lines.append("Checks")
    lines.append("------")
    lines.append(f"  [1] highest-rate-first total matches C* within {TOL:.0e}: "
                 f"{'PASS' if check_hf else 'FAIL'}  (diff = {hf_repay - cstar:+.3e})")
    lines.append(f"  [2] smallest-balance-first total >= C*: "
                 f"{'PASS' if check_sbf else 'FAIL'}  (diff = {sbf_repay - cstar:+.6f})")
    lines.append(f"  [3] no rule beats the optimizer: "
                 f"{'PASS' if not bug else 'BUG: a rule beat the optimizer'}")
    lines.append("")
    lines.append(f"C* (optimizer total repayment) = {fmt(cstar)}")
    report = "\n".join(lines)
    (OUTPUTS / "comparison.txt").write_text(report + "\n")

    # console summary
    print(report)
    print(f"\nwrote: {csv_path.name}, comparison.txt")

    sys_exit = 0 if (check_hf and check_sbf and not bug) else 1
    return sys_exit


if __name__ == "__main__":
    import sys
    sys.exit(main())