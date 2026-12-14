#!/usr/bin/env python3
"""
Independent verifier for outputs/repayment_schedule.csv (synthetic debt repayment).

Reads ONLY examples/*.csv, outputs/repayment_schedule.csv and outputs/summary.txt.
Does NOT import optimize_debt.py and does NOT use PuLP/numpy -- plain Python stdlib.

Rebuilds balances from payments:  b_i,t = (1+r_i)*b_i,t-1 - p_i,t  (b_i,0 = B_i)
and independently checks the saved schedule.

Usage:
    python3 check.py            # verify the real schedule, write check_report.txt
    python3 check.py --selftest # corrupt a temp copy and confirm failure is detected
"""

import argparse
import csv
import io
import os
import re
import shutil
import sys
import tempfile
import datetime

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EXAMPLES = BASE / "examples"
OUTPUTS = BASE / "outputs"

EPS_MIN = 1e-4      # absolute floor for the scale-aware numerical tolerance
EPS_SCALE = 1e-8    # relative-to-total-principal component of the tolerance
EPS = EPS_MIN       # per-run tolerance: max(EPS_MIN, EPS_SCALE * total_principal)
REF_TOL = 1e-3      # tolerance for the greedy reference check (unchanged)
T = 12
CURRENCY = "HKD"


def tolerance(total_principal):
    return max(EPS_MIN, EPS_SCALE * total_principal)


def load_csv(path):
    lines = path.read_text().splitlines()
    data_lines = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    reader = csv.reader(io.StringIO("\n".join(data_lines)))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        raise ValueError(f"{path.name}: empty")
    return [h.strip() for h in rows[0]], rows[1:]


def parse_examples():
    _, b1 = load_csv(EXAMPLES / "debts.csv")
    _, b2 = load_csv(EXAMPLES / "monthly_rates.csv")
    _, b3 = load_csv(EXAMPLES / "monthly_budget.csv")

    debts = {}
    for row in b1:
        debts[row[0].strip()] = float(row[2].strip())

    rates = {}
    for row in b2:
        rates[row[0].strip()] = float(row[1].strip())

    budgets = {}
    for row in b3:
        budgets[int(row[0].strip())] = float(row[1].strip())

    return debts, rates, budgets


def parse_schedule(path):
    header, body = load_csv(path)
    if header != ["debt_id", "month", "payment", "interest", "balance"]:
        raise ValueError(f"{Path(path).name}: unexpected header {header}")
    sched = {}
    for row in body:
        if len(row) != 5:
            raise ValueError(f"{Path(path).name}: malformed row {row}")
        did = row[0].strip()
        month = int(row[1].strip())
        sched[(did, month)] = {
            "payment": float(row[2].strip()),
            "interest": float(row[3].strip()),
            "balance": float(row[4].strip()),
        }
    return sched


def parse_summary():
    text = (OUTPUTS / "summary.txt").read_text()
    cstar = None
    rstar = None
    m = re.search(r"C\*\s*\(minimum total payment\)\s*=\s*([0-9.]+)", text)
    if m:
        cstar = float(m.group(1))
    m2 = re.search(r"r\*\s*\(earliest payoff month\)\s*=\s*(\d+)", text)
    if m2:
        rstar = int(m2.group(1))
    return cstar, rstar


def rebuild(debts, rates, sched):
    b = {}
    I = {}
    for i in debts:
        b_prev = debts[i]
        for t in range(1, T + 1):
            interest = rates[i] * b_prev
            pay = sched[(i, t)]["payment"]
            I[(i, t)] = interest
            b_cur = (1 + rates[i]) * b_prev - pay
            b[(i, t)] = b_cur
            b_prev = b_cur
    return b, I


def greedy_reference(debts, rates, budgets):
    """Highest-rate-first (avalanche) greedy rule -- a reference, not an LP."""
    order = sorted(debts, key=lambda i: -rates[i])
    bal = {i: debts[i] for i in debts}
    total = 0.0
    payoff = None
    for t in range(1, T + 1):
        remaining = budgets[t]
        for i in order:
            if bal[i] <= 1e-12:
                continue
            owed = (1 + rates[i]) * bal[i]
            pay = min(remaining, owed)
            bal[i] = owed - pay
            remaining -= pay
            total += pay
        if all(bal[i] <= 1e-12 for i in debts):
            payoff = t
            break
    return total, payoff


def verify(debts, rates, budgets, sched, cstar, rstar):
    results = []
    debt_ids = list(debts.keys())
    b, I = rebuild(debts, rates, sched)

    # ---- 1. budget cap ----
    max_over = -1e18
    worst_t = None
    for t in range(1, T + 1):
        tot = sum(sched[(i, t)]["payment"] for i in debt_ids)
        over = tot - budgets[t]
        if over > max_over:
            max_over = over
            worst_t = t
    results.append({
        "name": "Budget cap (sum p_i,t <= M_t + eps)",
        "expected": f"<= {budgets[1]:.6f} + {EPS:.0e} every month",
        "actual": f"max monthly sum = {max_over + budgets[worst_t]:.6f} (month {worst_t})",
        "difference": max_over,
        "pass": max_over <= EPS,
    })

    # ---- 2. payment bounds: 0 <= p <= (1+r_i)*b_i,t-1 ----
    max_upper_viol = -1e18
    min_pay = 1e18
    for i in debt_ids:
        b_prev = debts[i]
        for t in range(1, T + 1):
            p = sched[(i, t)]["payment"]
            min_pay = min(min_pay, p)
            viol = p - (1 + rates[i]) * b_prev
            if viol > max_upper_viol:
                max_upper_viol = viol
            b_prev = b[(i, t)]
    ok2 = (min_pay >= -EPS) and (max_upper_viol <= EPS)
    results.append({
        "name": "Payment bounds (0 <= p <= (1+r_i)*b_i,t-1)",
        "expected": "p >= 0 and p <= (1+r_i)*b_i,t-1",
        "actual": f"min p = {min_pay:.6f}, max upper-viol = {max_upper_viol:.3e}",
        "difference": max_upper_viol,
        "pass": ok2,
    })

    # ---- 3. balances: b >= -eps, and b_i,T = 0 ----
    min_bal = min(b[(i, t)] for i in debt_ids for t in range(1, T + 1))
    max_bt = max(abs(b[(i, T)]) for i in debt_ids)
    ok3 = (min_bal >= -EPS) and (max_bt <= EPS)
    results.append({
        "name": "Balances (b_i,t >= -eps, b_i,T = 0)",
        "expected": "b_i,t >= -eps and b_i,T = 0",
        "actual": f"min b = {min_bal:.3e}, max|b_i,T| = {max_bt:.3e}",
        "difference": max_bt,
        "pass": ok3,
    })

    # ---- 4. identity: total payments == principal + total interest ----
    total_payment = sum(sched[(i, t)]["payment"] for i in debt_ids for t in range(1, T + 1))
    total_principal = sum(debts.values())
    total_interest = sum(I[(i, t)] for i in debt_ids for t in range(1, T + 1))
    diff_id = total_payment - (total_principal + total_interest)
    results.append({
        "name": "Identity (payments == principal + interest)",
        "expected": f"{total_payment:.6f} == {total_principal:.6f} + {total_interest:.6f}",
        "actual": f"payments={total_payment:.6f}, principal+interest={total_principal + total_interest:.6f}",
        "difference": diff_id,
        "pass": abs(diff_id) <= EPS,
    })

    # ---- 5. recomputed balances match CSV balances ----
    max_bal_diff = 0.0
    for i in debt_ids:
        for t in range(1, T + 1):
            d = abs(b[(i, t)] - sched[(i, t)]["balance"])
            if d > max_bal_diff:
                max_bal_diff = d
    results.append({
        "name": "Rebuilt balances match CSV balances",
        "expected": f"|b_rebuilt - b_csv| <= {EPS:.0e}",
        "actual": f"max |diff| = {max_bal_diff:.3e}",
        "difference": max_bal_diff,
        "pass": max_bal_diff <= EPS,
    })

    # ---- 6. last nonzero-payment month == r* ----
    last_pay_month = None
    for t in range(1, T + 1):
        if any(sched[(i, t)]["payment"] > 1e-6 for i in debt_ids):
            last_pay_month = t
    ok6 = (last_pay_month == rstar)
    results.append({
        "name": "Last nonzero-payment month == r*",
        "expected": f"r* = {rstar}",
        "actual": f"last nonzero payment month = {last_pay_month}",
        "difference": (last_pay_month or 0) - (rstar or 0),
        "pass": ok6,
    })

    # ---- 7. greedy reference check ----
    g_total, g_payoff = greedy_reference(debts, rates, budgets)
    d_total = g_total - (cstar or 0.0)
    ok7 = (abs(d_total) <= REF_TOL) and (g_payoff == rstar)
    results.append({
        "name": "Reference check (greedy highest-rate-first)",
        "expected": f"total ~= {cstar:.6f} (tol {REF_TOL:.0e}), payoff = {rstar}",
        "actual": f"greedy total = {g_total:.6f}, payoff = {g_payoff}",
        "difference": d_total,
        "pass": ok7,
    })

    # ---- 8. input integrity ----
    # 8a: exactly N debts (as in the input) x 12 months, no duplicate/missing (debt,month)
    n_debts = len(debt_ids)
    n_rows = len(sched)
    months_ok = all(set(m for (i, m) in sched if i == d) == set(range(1, T + 1)) for d in debt_ids)
    ok8a = (n_rows == n_debts * T) and months_ok
    # 8b: debt_id set matches input
    ok8b = (set(d for (d, m) in sched) == set(debt_ids))
    # 8c: no payment after a debt reaches 0
    ok8c = True
    for i in debt_ids:
        clear_month = None
        for t in range(1, T + 1):
            if b[(i, t)] <= EPS:
                clear_month = t
                break
        if clear_month is None:
            ok8c = False
            continue
        for t in range(clear_month + 1, T + 1):
            if sched[(i, t)]["payment"] > EPS:
                ok8c = False
    ok8 = ok8a and ok8b and ok8c
    results.append({
        "name": "Input integrity (Nx12, ids match, no pay after clear)",
        "expected": f"{n_debts} debts x 12 months; ids match input; no payment after debt cleared",
        "actual": f"{n_debts} debts x {n_rows} rows; ids_match={ok8b}; no_pay_after_clear={ok8c}",
        "difference": 0.0 if ok8 else 1.0,
        "pass": ok8,
    })

    all_pass = all(r["pass"] for r in results)
    return all_pass, results


def fmt_diff(d):
    return f"{d:.3e}"


def render_report(results, all_pass):
    lines = []
    lines.append("Independent verification report")
    lines.append("================================")
    lines.append(f"generated: {datetime.datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"epsilon = {EPS:.6f} (scale-aware) ; reference tolerance = {REF_TOL:.0e}")
    lines.append("")

    header = ["#", "Check", "Expected", "Actual", "Difference", "Result"]
    rows = []
    for idx, r in enumerate(results, 1):
        rows.append([
            str(idx),
            r["name"],
            r["expected"],
            r["actual"],
            fmt_diff(r["difference"]),
            "PASS" if r["pass"] else "FAIL",
        ])
    widths = [max(len(str(cell)) for cell in col) for col in zip(*([header] + rows))]
    def fmt_row(cells):
        return " | ".join(str(c).ljust(w) for c, w in zip(cells, widths))
    lines.append(fmt_row(header))
    lines.append("-+-".join("-" * w for w in widths))
    for row in rows:
        lines.append(fmt_row(row))
    lines.append("")
    lines.append(f"OVERALL: {'ALL PASS' if all_pass else 'FAILURES DETECTED'}")
    return "\n".join(lines)


def write_report(results, all_pass):
    (OUTPUTS / "check_report.txt").write_text(render_report(results, all_pass) + "\n")


def print_report(results, all_pass):
    print(render_report(results, all_pass))


def append_runlog(cmd, exit_code):
    line = f"{datetime.datetime.now().isoformat(timespec='seconds')} | check.py | command={cmd} | exit_code={exit_code}"
    with (OUTPUTS / "run_log.txt").open("a") as f:
        f.write(line + "\n")


def mutate_csv(path, debt_id, month, delta):
    lines = path.read_text().splitlines()
    out = []
    for ln in lines:
        if ln.startswith(f"{debt_id},{month},"):
            parts = ln.split(",")
            parts[2] = f"{float(parts[2]) + delta:.6f}"
            ln = ",".join(parts)
        out.append(ln)
    path.write_text("\n".join(out) + "\n")


def run_normal():
    global EPS
    debts, rates, budgets = parse_examples()
    EPS = tolerance(sum(debts.values()))
    sched = parse_schedule(OUTPUTS / "repayment_schedule.csv")
    cstar, rstar = parse_summary()
    all_pass, results = verify(debts, rates, budgets, sched, cstar, rstar)
    write_report(results, all_pass)
    print_report(results, all_pass)
    return 0 if all_pass else 1


def run_selftest():
    global EPS
    debts, rates, budgets = parse_examples()
    EPS = tolerance(sum(debts.values()))
    cstar, rstar = parse_summary()

    fd, tmp_name = tempfile.mkstemp(suffix=".csv", prefix="check_selftest_", dir=str(OUTPUTS))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copyfile(OUTPUTS / "repayment_schedule.csv", tmp_path)
        mutate_csv(tmp_path, "A", 1, +100.0)
        print(f"[self-test] corrupted temp schedule: {tmp_path.name} (A, month 1, +100)")
        sched = parse_schedule(tmp_path)
        all_pass, results = verify(debts, rates, budgets, sched, cstar, rstar)
        print_report(results, all_pass)
        if all_pass:
            print("SELF-TEST FAIL: corruption was NOT detected (expected FAIL / exit 1)")
            return 1
        else:
            print("SELF-TEST PASS: corrupted schedule correctly rejected (FAIL + exit 1)")
            return 0
    finally:
        os.unlink(tmp_path)


def main(argv=None):
    global EXAMPLES, OUTPUTS
    parser = argparse.ArgumentParser(description="Independent schedule verifier")
    parser.add_argument("--selftest", action="store_true",
                        help="corrupt a temp copy and confirm failure is detected")
    parser.add_argument("--examples", default=str(EXAMPLES),
                        help="directory containing the three input CSVs (default: examples/)")
    parser.add_argument("--outputs", default=str(OUTPUTS),
                        help="directory with repayment_schedule.csv + summary.txt (default: outputs/)")
    args = parser.parse_args(argv)
    EXAMPLES = Path(args.examples)
    OUTPUTS = Path(args.outputs)
    cmd = "python3 check.py" + (" --selftest" if args.selftest else "")
    code = run_selftest() if args.selftest else run_normal()
    append_runlog(cmd, code)
    sys.exit(code)


if __name__ == "__main__":
    main()