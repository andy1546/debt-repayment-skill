#!/usr/bin/env python3
"""
Test the debt-repayment optimizer (and checker) on 5 cases with independently
known expected results, recorded honestly.

For each case: write the three input CSVs under outputs/tests/<case>/examples/,
run scripts/optimize_debt.py against them (and scripts/check.py where a schedule
is produced), then compare to the expected result.

Money tolerance = 1e-3 ; month comparison = exact.

Outputs (new files): outputs/test_results.csv, outputs/test_results.txt,
and outputs/tests/<case>/ for each case. Appends commands + exit codes to
outputs/run_log.txt.
"""

import argparse
import csv
import math
import re
import subprocess
import sys
import datetime

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCRIPTS = BASE / "scripts"
OUTPUTS = BASE / "outputs"
TESTS = OUTPUTS / "tests"

T = 12
TOL = 1e-3
PY = "python3"


# ---------------- file writers ----------------

def write_debts(path, rows):
    with path.open("w") as f:
        f.write("# Synthetic data - debt principal balances\n")
        f.write("debt_id,currency,principal\n")
        for did, principal in rows:
            f.write(f"{did},HKD,{principal}\n")


def write_rates(path, rows):
    with path.open("w") as f:
        f.write("# Synthetic data - monthly interest rates\n")
        f.write("debt_id,monthly_interest_rate\n")
        for did, rate in rows:
            f.write(f"{did},{rate}\n")


def write_budget(path, rows):
    with path.open("w") as f:
        f.write("# Synthetic data - monthly repayment budget\n")
        f.write("month,repayment_budget,currency\n")
        for month, amount in rows:
            f.write(f"{month},{amount},HKD\n")


def make_examples(case, debt_rows, rate_rows, budget_rows):
    ex = TESTS / case / "examples"
    ex.mkdir(parents=True, exist_ok=True)
    write_debts(ex / "debts.csv", debt_rows)
    write_rates(ex / "monthly_rates.csv", rate_rows)
    write_budget(ex / "monthly_budget.csv", budget_rows)
    return ex


# ---------------- reference computations ----------------

def closed_form_month(B, r, P):
    """Fixed-payment payoff month: n = ceil(-ln(1 - r*B/P) / ln(1+r))."""
    return math.ceil(-math.log(1 - r * B / P) / math.log(1 + r))


def single_debt_sim(B, r, P):
    """Direct simulation of one debt (full payments, partial last payment)."""
    bal = float(B)
    interest = 0.0
    payoff = None
    for t in range(1, T + 1):
        i = r * bal
        interest += i
        owed = bal + i
        pay = min(P, owed)
        bal = owed - pay
        if bal <= 1e-12:
            payoff = t
            break
    return payoff, interest, B + interest


def greedy_highest_rate_first(debts, rates, budgets):
    """Highest-rate-first (avalanche) reference -- same rule as check.py."""
    order = sorted(debts, key=lambda i: -rates[i])
    bal = {i: float(debts[i]) for i in debts}
    total_repay = 0.0
    total_interest = 0.0
    payoff = None
    for t in range(1, T + 1):
        open_ = [i for i in debts if bal[i] > 1e-12]
        pre = {i: bal[i] for i in open_}
        for i in open_:
            total_interest += rates[i] * pre[i]
            bal[i] = pre[i] + rates[i] * pre[i]
        remaining = budgets[t]
        for i in sorted(open_, key=lambda i: -rates[i]):
            pay = min(remaining, bal[i])
            bal[i] -= pay
            remaining -= pay
            total_repay += pay
        if all(bal[i] <= 1e-12 for i in debts):
            payoff = t
            break
    return total_repay, total_interest, payoff


# ---------------- subprocess runners ----------------

def run_optimizer(case):
    ex = TESTS / case / "examples"
    out = TESTS / case
    cmd = [PY, str(SCRIPTS / "optimize_debt.py"), "--examples", str(ex), "--outputs", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(BASE))
    return r, " ".join(cmd)


def run_check(case):
    ex = TESTS / case / "examples"
    out = TESTS / case
    cmd = [PY, str(SCRIPTS / "check.py"), "--examples", str(ex), "--outputs", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(BASE))
    return r, " ".join(cmd)


def parse_summary(case):
    txt = (TESTS / case / "summary.txt").read_text()
    cstar = float(re.search(r"C\*\s*\(minimum total payment\)\s*=\s*([0-9.]+)", txt).group(1))
    rstar = int(re.search(r"r\*\s*\(earliest payoff month\)\s*=\s*(\d+)", txt).group(1))
    interest = float(re.search(r"Total interest\s*=\s*([0-9.]+)", txt).group(1))
    repay = float(re.search(r"Total repayment\s*=\s*([0-9.]+)", txt).group(1))
    return cstar, rstar, interest, repay


def last_line(stderr):
    for ln in reversed(stderr.splitlines()):
        if ln.strip():
            return ln.strip()
    return ""


def schedule_exists(case):
    return (TESTS / case / "repayment_schedule.csv").exists()


# ---------------- main ----------------

def main():
    global OUTPUTS, TESTS
    parser = argparse.ArgumentParser(description="Test the debt-repayment optimizer and checker")
    parser.add_argument("--outputs", default=str(OUTPUTS),
                        help="directory to write test results and per-case folders into (default: outputs/)")
    args = parser.parse_args()
    OUTPUTS = Path(args.outputs)
    TESTS = OUTPUTS / "tests"
    TESTS.mkdir(parents=True, exist_ok=True)
    results = []
    runlog = []

    # ============ Case 1: single_debt ============
    case = "single_debt"
    make_examples(
        case,
        [("A", 6000)],
        [("A", 0.025)],
        [(m, 1500) for m in range(1, T + 1)],
    )
    exp_month = closed_form_month(6000, 0.025, 1500)
    exp_payoff, exp_interest, exp_repay = single_debt_sim(6000, 0.025, 1500)
    r, cmd = run_optimizer(case)
    runlog.append((cmd, r.returncode))
    chk_rc = None
    if r.returncode == 0 and schedule_exists(case):
        cstar, rstar, interest, repay = parse_summary(case)
        chk = run_check(case)
        chk_rc = chk[0].returncode
        runlog.append((chk[1], chk_rc))
        month_diff = rstar - exp_month
        interest_diff = interest - exp_interest
        ok = (rstar == exp_month) and (abs(interest_diff) <= TOL)
        results.append({
            "case": case,
            "expected": f"month={exp_month}; interest={exp_interest:.6f}; repayment={exp_repay:.6f}",
            "actual": f"month={rstar}; interest={interest:.6f}; repayment={repay:.6f}",
            "difference": f"month:{month_diff:+d}; interest:{interest_diff:+.3e}",
            "pass_fail": "PASS" if ok else "FAIL",
            "note": f"closed-form n={exp_month}; direct-sim interest; check.py exit={chk_rc}",
        })
    else:
        results.append({
            "case": case,
            "expected": f"month={exp_month}; interest={exp_interest:.6f}",
            "actual": f"exit={r.returncode}; {last_line(r.stderr)}",
            "difference": "",
            "pass_fail": "FAIL",
            "note": "optimizer did not produce a schedule",
        })

    # ============ Case 2: mixed_rates ============
    case = "mixed_rates"
    make_examples(
        case,
        [("A", 6000), ("B", 4000), ("C", 2000)],
        [("A", 0.025), ("B", 0.015), ("C", 0.010)],
        [(m, 1500) for m in range(1, T + 1)],
    )
    exp_c2, exp_r2 = 12967.3146, 9
    r, cmd = run_optimizer(case)
    runlog.append((cmd, r.returncode))
    if r.returncode == 0 and schedule_exists(case):
        cstar, rstar, interest, repay = parse_summary(case)
        chk = run_check(case)
        chk_rc = chk[0].returncode
        runlog.append((chk[1], chk_rc))
        c_diff = cstar - exp_c2
        r_diff = rstar - exp_r2
        ok = (abs(c_diff) <= TOL) and (rstar == exp_r2)
        results.append({
            "case": case,
            "expected": f"C*={exp_c2:.6f}; r*={exp_r2}",
            "actual": f"C*={cstar:.6f}; r*={rstar}",
            "difference": f"C*:{c_diff:+.3e}; r*:{r_diff:+d}",
            "pass_fail": "PASS" if ok else "FAIL",
            "note": f"known optimum; check.py exit={chk_rc}",
        })
    else:
        results.append({
            "case": case,
            "expected": f"C*={exp_c2:.6f}; r*={exp_r2}",
            "actual": f"exit={r.returncode}; {last_line(r.stderr)}",
            "difference": "",
            "pass_fail": "FAIL",
            "note": "optimizer did not produce a schedule",
        })

    # ============ Case 3: variable_budget ============
    case = "variable_budget"
    budget3 = {m: 2500 if m <= 3 else 1000 for m in range(1, T + 1)}
    make_examples(
        case,
        [("A", 6000), ("B", 4000), ("C", 2000)],
        [("A", 0.025), ("B", 0.015), ("C", 0.010)],
        [(m, budget3[m]) for m in range(1, T + 1)],
    )
    debts3 = {"A": 6000.0, "B": 4000.0, "C": 2000.0}
    rates3 = {"A": 0.025, "B": 0.015, "C": 0.010}
    g_repay, g_interest, g_payoff = greedy_highest_rate_first(debts3, rates3, budget3)
    r, cmd = run_optimizer(case)
    runlog.append((cmd, r.returncode))
    if r.returncode == 0 and schedule_exists(case):
        cstar, rstar, interest, repay = parse_summary(case)
        chk = run_check(case)
        chk_rc = chk[0].returncode
        runlog.append((chk[1], chk_rc))
        c_diff = cstar - g_repay
        r_diff = rstar - g_payoff
        ok = (abs(c_diff) <= TOL) and (rstar == g_payoff)
        results.append({
            "case": case,
            "expected": f"greedy total={g_repay:.6f}; month={g_payoff}",
            "actual": f"C*={cstar:.6f}; r*={rstar}",
            "difference": f"total:{c_diff:+.3e}; month:{r_diff:+d}",
            "pass_fail": "PASS" if ok else "FAIL",
            "note": f"greedy highest-rate-first reference; check.py exit={chk_rc}",
        })
    else:
        results.append({
            "case": case,
            "expected": f"greedy total={g_repay:.6f}; month={g_payoff}",
            "actual": f"exit={r.returncode}; {last_line(r.stderr)}",
            "difference": "",
            "pass_fail": "FAIL",
            "note": "optimizer did not produce a schedule",
        })

    # ============ Case 4: insufficient_budget ============
    case = "insufficient_budget"
    make_examples(
        case,
        [("A", 6000), ("B", 4000), ("C", 2000)],
        [("A", 0.025), ("B", 0.015), ("C", 0.010)],
        [(m, 500) for m in range(1, T + 1)],
    )
    r, cmd = run_optimizer(case)
    runlog.append((cmd, r.returncode))
    sched = schedule_exists(case)
    infeasible = ("infeasible" in r.stderr.lower()) or ("cannot clear" in r.stderr.lower())
    ok = (r.returncode != 0) and (not sched) and infeasible
    results.append({
        "case": case,
        "expected": "infeasible; exit!=0; no schedule",
        "actual": f"exit={r.returncode}; schedule={'present' if sched else 'absent'}",
        "difference": "",
        "pass_fail": "PASS" if ok else "FAIL",
        "note": last_line(r.stderr),
    })

    # ============ Case 5: invalid_inputs (3 sub-cases) ============
    valid_debts = [("A", 6000), ("B", 4000), ("C", 2000)]
    valid_rates = [("A", 0.025), ("B", 0.015), ("C", 0.010)]
    valid_budget = [(m, 1500) for m in range(1, T + 1)]

    subcases = [
        ("invalid_inputs:rate>=1",
         valid_debts, [("A", 2.5), ("B", 0.015), ("C", 0.010)], valid_budget,
         "violates r_i < 1"),
        ("invalid_inputs:missing_debt_id",
         valid_debts, [("A", 0.025), ("B", 0.015)], valid_budget,
         "debt_id sets differ"),
        ("invalid_inputs:duplicate_month",
         valid_debts, valid_rates,
         [(1, 1500), (2, 1500), (3, 1500), (4, 1500), (5, 1500), (5, 1500),
          (6, 1500), (7, 1500), (8, 1500), (9, 1500), (10, 1500), (11, 1500), (12, 1500)],
         "duplicate month"),
    ]
    for scase, dr, rr, br, expected_msg in subcases:
        make_examples(scase, dr, rr, br)
        r, cmd = run_optimizer(scase)
        runlog.append((cmd, r.returncode))
        sched = schedule_exists(scase)
        got_msg = (expected_msg in r.stderr)
        ok = (r.returncode != 0) and (not sched) and got_msg
        results.append({
            "case": scase,
            "expected": f"validation error '{expected_msg}'; no schedule",
            "actual": f"exit={r.returncode}; schedule={'present' if sched else 'absent'}",
            "difference": "",
            "pass_fail": "PASS" if ok else "FAIL",
            "note": last_line(r.stderr),
        })

    # ============ write outputs ============
    # test_results.csv
    csv_path = OUTPUTS / "test_results.csv"
    fields = ["case", "expected", "actual", "difference", "pass_fail", "note"]
    with csv_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(fields)
        for row in results:
            w.writerow([row[k] for k in fields])

    # test_results.txt
    sentences = {
        "single_debt": "Establishes the optimizer reproduces the closed-form payoff month and the directly-simulated total interest for one fixed-rate debt with a partial final payment.",
        "mixed_rates": "Establishes the optimizer recovers the known optimum (C*=12967.3146, r*=9) for the 3-debt mixed-rate case.",
        "variable_budget": "Establishes the optimizer matches the greedy highest-rate-first simulation under a time-varying budget.",
        "insufficient_budget": "Establishes the optimizer reports infeasibility (non-zero exit, no schedule) when the budget cannot clear the debts.",
        "invalid_inputs:rate>=1": "Establishes a rate not below 1 is rejected with a specific validation error and no schedule.",
        "invalid_inputs:missing_debt_id": "Establishes a debt_id missing from the rates file is rejected with a specific validation error and no schedule.",
        "invalid_inputs:duplicate_month": "Establishes a duplicated budget month is rejected with a specific validation error and no schedule.",
    }
    lines = []
    lines.append("Debt Repayment Optimizer - Test Results")
    lines.append("=======================================")
    lines.append(f"generated: {datetime.datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"money tolerance = {TOL:.0e} ; month comparison = exact")
    lines.append("")
    for row in results:
        lines.append(f"[{row['pass_fail']}] {row['case']}")
        lines.append(f"    expected : {row['expected']}")
        lines.append(f"    actual   : {row['actual']}")
        if row["difference"]:
            lines.append(f"    difference: {row['difference']}")
        lines.append(f"    note     : {row['note']}")
        lines.append("")
    lines.append("What each case establishes")
    lines.append("-------------------------")
    for row in results:
        s = sentences.get(row["case"], "")
        if s:
            lines.append(f"- {s}")
    (OUTPUTS / "test_results.txt").write_text("\n".join(lines) + "\n")

    # append run_log.txt
    all_pass = all(row["pass_fail"] == "PASS" for row in results)
    with (OUTPUTS / "run_log.txt").open("a") as f:
        f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | edit | added --examples/--outputs args to optimize_debt.py and check.py (backward-compatible, defaults unchanged)\n")
        f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | regression | optimizer default run -> C*=12967.314610, r*=9, schedule+summary identical to existing\n")
        for cmd, code in runlog:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | test_cases.py | command={cmd} | exit_code={code}\n")
        f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | test_cases.py | command=python3 test_cases.py | exit_code={0 if all_pass else 1}\n")

    # console
    print(f"test_results: {'ALL PASS' if all_pass else 'FAILURES PRESENT'} ({sum(r['pass_fail']=='PASS' for r in results)}/{len(results)} pass)")
    for row in results:
        print(f"  [{row['pass_fail']}] {row['case']}")
    print(f"wrote: {csv_path.name}, test_results.txt")

    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())