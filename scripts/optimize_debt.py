#!/usr/bin/env python3
"""
Debt-repayment linear-programming optimizer (synthetic example).

Reads three CSVs under examples/ and computes:
  Stage 1: minimize total repayment over horizon T=12 -> C*
  Stage 2: earliest payoff month r* among schedules with total repayment <= C* + 1e-6

Writes to outputs/:
  repayment_schedule.csv
  summary.txt
  run_log.txt

Interest rate r_i is a fixed constant per debt (intentional simplification).
Stage 1's optimal solution is not necessarily unique.
"""

import argparse
import csv
import io
import sys
import datetime

from pathlib import Path

import pulp

BASE = Path(__file__).resolve().parent.parent
EXAMPLES = BASE / "examples"
OUTPUTS = BASE / "outputs"

T = 12
EPS = 1e-6
CURRENCY = "HKD"
IDTOL = 1e-3  # tolerance (HKD) for the payment == principal + interest identity
EPS_MIN = 1e-4   # absolute floor for the scale-aware numerical tolerance
EPS_SCALE = 1e-8  # relative-to-total-principal component of the tolerance


def scale_eps(total_principal):
    """Scale-aware numerical tolerance: max(1e-4, 1e-8 * total_principal)."""
    return max(EPS_MIN, EPS_SCALE * total_principal)


def log(msg):
    print(msg)


def fmt(x):
    if abs(x) < 1e-9:
        return "0.000000"
    return f"{x:.6f}"


def load_csv(path):
    lines = path.read_text().splitlines()
    data_lines = [
        ln for ln in lines
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not data_lines:
        raise ValueError(f"{path.name}: no header row found (file empty or only comments)")
    reader = csv.reader(io.StringIO("\n".join(data_lines)))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        raise ValueError(f"{path.name}: no data rows found")
    header = [h.strip() for h in rows[0]]
    body = rows[1:]
    return header, body


def parse_debts(header, body):
    if header != ["debt_id", "currency", "principal"]:
        raise ValueError(f"debts.csv: unexpected header {header}")
    debts = {}
    order = []
    for row in body:
        if len(row) != 3:
            raise ValueError(f"debts.csv: malformed row {row}")
        did = row[0].strip()
        cur = row[1].strip()
        try:
            principal = float(row[2].strip())
        except ValueError:
            raise ValueError(f"debts.csv: non-numeric principal in row {row}")
        if did in debts:
            raise ValueError(f"debts.csv: duplicate debt_id '{did}'")
        if principal < 0:
            raise ValueError(f"debts.csv: negative principal for '{did}'")
        if cur != CURRENCY:
            raise ValueError(f"debts.csv: currency '{cur}' for '{did}' != {CURRENCY}")
        debts[did] = principal
        order.append(did)
    return debts, order


def parse_rates(header, body):
    if header != ["debt_id", "monthly_interest_rate"]:
        raise ValueError(f"monthly_rates.csv: unexpected header {header}")
    rates = {}
    for row in body:
        if len(row) != 2:
            raise ValueError(f"monthly_rates.csv: malformed row {row}")
        did = row[0].strip()
        try:
            rate = float(row[1].strip())
        except ValueError:
            raise ValueError(f"monthly_rates.csv: non-numeric rate in row {row}")
        if did in rates:
            raise ValueError(f"monthly_rates.csv: duplicate debt_id '{did}'")
        if rate < 0:
            raise ValueError(f"monthly_rates.csv: negative rate for '{did}' (must satisfy 0 <= r_i < 1)")
        if rate >= 1:
            raise ValueError(f"monthly_rates.csv: rate {rate} for '{did}' violates r_i < 1")
        rates[did] = rate
    return rates


def parse_budget(header, body):
    if header != ["month", "repayment_budget", "currency"]:
        raise ValueError(f"monthly_budget.csv: unexpected header {header}")
    budgets = {}
    for row in body:
        if len(row) != 3:
            raise ValueError(f"monthly_budget.csv: malformed row {row}")
        try:
            month = int(row[0].strip())
        except ValueError:
            raise ValueError(f"monthly_budget.csv: non-integer month in row {row}")
        try:
            amount = float(row[1].strip())
        except ValueError:
            raise ValueError(f"monthly_budget.csv: non-numeric budget in row {row}")
        cur = row[2].strip()
        if month in budgets:
            raise ValueError(f"monthly_budget.csv: duplicate month '{month}'")
        if amount < 0:
            raise ValueError(f"monthly_budget.csv: negative budget for month {month}")
        if cur != CURRENCY:
            raise ValueError(f"monthly_budget.csv: currency '{cur}' for month {month} != {CURRENCY}")
        budgets[month] = amount
    if set(budgets.keys()) != set(range(1, T + 1)):
        raise ValueError(f"monthly_budget.csv: months must be exactly 1..{T}, got {sorted(budgets.keys())}")
    return budgets


def build_model(debts, rates, budgets, horizon):
    """
    Returns (prob, p, b, I) where:
      p[(i,t)] = payment variables
      b[(i,t)] = balance expression after month t
      I[(i,t)] = interest in month t
    Model includes non-negativity of balance (p <= (1+r)*b_prev) and
    the budget constraints for t=1..horizon. Clearing constraints are added by caller.
    """
    prob = pulp.LpProblem("debt_repayment", pulp.LpMinimize)
    debt_ids = list(debts.keys())
    p = pulp.LpVariable.dicts("p", (debt_ids, range(1, horizon + 1)), lowBound=0)
    b = {}
    I = {}
    for i in debt_ids:
        r = rates[i]
        b_prev = debts[i]  # b_i,0 = B_i (float)
        for t in range(1, horizon + 1):
            interest = r * b_prev            # I_i,t = r_i * b_i,t-1
            I[(i, t)] = interest
            b_cur = (1 + r) * b_prev - p[i][t]   # b_i,t = b_i,t-1 + I_i,t - p_i,t
            b[(i, t)] = b_cur
            prob += p[i][t] <= (1 + r) * b_prev, f"bal_nonneg_{i}_{t}"
            b_prev = b_cur
    for t in range(1, horizon + 1):
        prob += pulp.lpSum(p[i][t] for i in debt_ids) <= budgets[t], f"budget_{t}"
    return prob, p, b, I


def extract_schedule(p, b, I, debt_ids, horizon, snap):
    """snapshot numeric values for all debts x months 1..horizon."""
    sched = {}
    for i in debt_ids:
        for t in range(1, horizon + 1):
            pay = pulp.value(p[i][t])
            interest = pulp.value(I[(i, t)])
            bal = pulp.value(b[(i, t)])
            if abs(bal) < snap:
                bal = 0.0
            sched[(i, t)] = (pay, interest, bal)
    return sched


def run_stage1(debts, rates, budgets):
    prob, p, b, I = build_model(debts, rates, budgets, T)
    for i in debts:
        prob += b[(i, T)] == 0, f"clear_T_{i}"
    prob += pulp.lpSum(p[i][t] for i in debts for t in range(1, T + 1)), "total_payment"
    status = prob.solve(pulp.PULP_CBC_CMD(msg=0))
    if pulp.LpStatus[prob.status] != "Optimal":
        raise RuntimeError(
            f"Stage 1 infeasible/not Optimal (status={pulp.LpStatus[prob.status]}). "
            f"Cannot clear all debts within {T} months under the given budget."
        )
    c_star = pulp.value(prob.objective)
    return c_star, prob, p, b, I


def min_total_by_h(debts, rates, budgets, h):
    """
    Return (status, min_total) for: clear all debts by month h with p_i,t = 0 for
    t > h, minimizing total payment. The "total payment <= C* + EPS" feasibility
    test is done by the caller comparing this min_total against C* + EPS. This is
    equivalent to the feasibility LP but numerically robust (avoids a near-equality
    constraint that CBC treats as infeasible at solver tolerance).
    """
    prob, p, b, I = build_model(debts, rates, budgets, T)
    for i in debts:
        prob += b[(i, h)] == 0, f"clear_h_{i}"
    for i in debts:
        for t in range(h + 1, T + 1):
            prob += p[i][t] == 0, f"zero_after_{i}_{t}"
    total = pulp.lpSum(p[i][t] for i in debts for t in range(1, h + 1))
    prob += total, "total_payment"
    prob.solve(pulp.PULP_CBC_CMD(msg=0))
    status = pulp.LpStatus[prob.status]
    if status == "Optimal":
        return status, pulp.value(prob.objective)
    return status, None


def reschedule_at(debts, rates, budgets, r_star):
    """Re-solve at r* (min total payment) and return the concrete schedule."""
    prob, p, b, I = build_model(debts, rates, budgets, T)
    for i in debts:
        prob += b[(i, r_star)] == 0, f"clear_{i}"
    for i in debts:
        for t in range(r_star + 1, T + 1):
            prob += p[i][t] == 0, f"zero_after_{i}_{t}"
    total = pulp.lpSum(p[i][t] for i in debts for t in range(1, r_star + 1))
    prob += total, "total_payment"
    prob.solve(pulp.PULP_CBC_CMD(msg=0))
    if pulp.LpStatus[prob.status] != "Optimal":
        raise RuntimeError(f"Re-solve at r*={r_star} not Optimal: {pulp.LpStatus[prob.status]}")
    return prob, p, b, I, pulp.value(total)


def main():
    global EXAMPLES, OUTPUTS
    parser = argparse.ArgumentParser(description="Debt-repayment LP optimizer")
    parser.add_argument("--examples", default=str(EXAMPLES),
                        help="directory containing the three input CSVs (default: examples/)")
    parser.add_argument("--outputs", default=str(OUTPUTS),
                        help="directory to write outputs into (default: outputs/)")
    args = parser.parse_args()
    EXAMPLES = Path(args.examples)
    OUTPUTS = Path(args.outputs)

    startup = datetime.datetime.now().isoformat(timespec="seconds")
    run_log_lines = [
        f"run started: {startup}",
        f"command: python3 {Path(__file__).name}",
        f"python: {sys.version.split()[0]}",
        f"solver: PuLP {pulp.__version__}",
        "solver backend: CBC (PULP_CBC_CMD)",
    ]

    # ---- parse & validate ----
    h1, b1 = load_csv(EXAMPLES / "debts.csv")
    h2, b2 = load_csv(EXAMPLES / "monthly_rates.csv")
    h3, b3 = load_csv(EXAMPLES / "monthly_budget.csv")

    log("Parsing CSVs (stripping '#' comment lines)...")
    debts, _order = parse_debts(h1, b1)
    rates = parse_rates(h2, b2)
    budgets = parse_budget(h3, b3)

    # debt_id sets identical across debts.csv and monthly_rates.csv
    if set(debts.keys()) != set(rates.keys()):
        raise ValueError(
            f"debt_id sets differ: debts={set(debts.keys())}, rates={set(rates.keys())}"
        )

    # currency consistency (validated per parsing) + non-negative (per parsing)
    log("Validation OK: 0<=r_i<1, currency HKD, matching debt_ids, months 1..12, non-negative, no duplicates.")

    # ---- stage 1 ----
    log("Stage 1: minimizing total repayment...")
    c_star, prob1, p1, b1v, I1v = run_stage1(debts, rates, budgets)
    run_log_lines.append(f"stage1: status=Optimal, C*={fmt(c_star)}")

    # ---- stage 2 ----
    log("Stage 2: finding earliest payoff month among min-cost schedules...")
    r_star = None
    fea_statuses = []
    for h in range(1, T + 1):
        st, min_val = min_total_by_h(debts, rates, budgets, h)
        fea_statuses.append((h, st, min_val))
        run_log_lines.append(
            f"stage2 h={h}: status={st}, min_total={fmt(min_val) if min_val is not None else 'n/a'}"
        )
        if st == "Optimal" and min_val <= c_star + EPS:
            r_star = h
            break
    if r_star is None:
        raise RuntimeError("Stage 2: no feasible min-cost payoff month found (unexpected).")

    # ---- re-solve at r* and export ----
    log(f"Re-solving at r*={r_star}...")
    prob2, p2, b2v, I2v, c_re = reschedule_at(debts, rates, budgets, r_star)
    run_log_lines.append(f"reschedule at r*={r_star}: status=Optimal, total={fmt(c_re)}")

    tol = scale_eps(sum(debts.values()))
    sched = extract_schedule(p2, b2v, I2v, list(debts.keys()), T, tol)

    # ---- self-checks ----
    log("Running self-checks...")
    debt_ids = list(debts.keys())
    budget_ok = True
    for t in range(1, T + 1):
        tot = sum(sched[(i, t)][0] for i in debt_ids)
        if tot > budgets[t] + tol:
            budget_ok = False
            log(f"  self-check FAIL: month {t} payment {tot} > budget {budgets[t]}")
    balance_ok = True
    for i in debt_ids:
        for t in range(1, T + 1):
            if sched[(i, t)][2] < -tol:
                balance_ok = False
                log(f"  self-check FAIL: debt {i} month {t} balance {sched[(i,t)][2]} < 0")
    total_payment = sum(sched[(i, t)][0] for i in debt_ids for t in range(1, T + 1))
    total_principal = sum(debts.values())
    total_interest = sum(sched[(i, t)][1] for i in debt_ids for t in range(1, T + 1))
    diff = total_payment - (total_principal + total_interest)
    identity_ok = abs(diff) <= IDTOL
    log(f"  total_payment={fmt(total_payment)}, principal={fmt(total_principal)}, interest={fmt(total_interest)}, diff={diff:.3e}")

    run_log_lines.append("self-checks:")
    run_log_lines.append(f"  budget (sum p_i,t <= M_t): {'PASS' if budget_ok else 'FAIL'}")
    run_log_lines.append(f"  non-negative balances: {'PASS' if balance_ok else 'FAIL'}")
    run_log_lines.append(f"  total payment == principal + interest: {'PASS' if identity_ok else 'FAIL'} (diff={diff:.3e})")

    # ---- write outputs ----
    OUTPUTS.mkdir(exist_ok=True)
    out_dir_note = f"outputs dir: {OUTPUTS}"

    # repayment_schedule.csv
    sched_path = OUTPUTS / "repayment_schedule.csv"
    with sched_path.open("w") as f:
        f.write("debt_id,month,payment,interest,balance\n")
        for i in debt_ids:
            for t in range(1, T + 1):
                pv, iv, bv = sched[(i, t)]
                f.write(f"{i},{t},{fmt(pv)},{fmt(iv)},{fmt(bv)}\n")
    run_log_lines.append(f"wrote: {sched_path.name}")

    # summary.txt
    sum_path = OUTPUTS / "summary.txt"
    with sum_path.open("w") as f:
        f.write("Debt Repayment Optimizer - Summary\n")
        f.write("==================================\n")
        f.write(f"Solver: PuLP {pulp.__version__} (CBC)\n")
        f.write(f"Python: {sys.version.split()[0]}\n")
        f.write(f"Tolerance: epsilon = {tol:.6f} HKD (scale-aware, max(1e-4, 1e-8*total_principal))\n\n")
        f.write("Inputs (synthetic, interest rate fixed per debt):\n")
        for i in debt_ids:
            f.write(f"  Debt {i}: principal={fmt(debts[i])} {CURRENCY}, monthly rate={rates[i]}\n")
        f.write(f"  Budget: {fmt(budgets[1])} {CURRENCY}/month for months 1..{T}\n\n")
        f.write("Stage 1 (minimize total repayment):\n")
        f.write(f"  C* (minimum total payment) = {fmt(c_star)}\n")
        f.write("  status = Optimal\n\n")
        f.write("Stage 2 (earliest payoff among min-cost schedules):\n")
        f.write(f"  r* (earliest payoff month) = {r_star}\n")
        f.write(f"  feasibility statuses: " + ", ".join(f"h={h}:{s}" for h, s, _ in fea_statuses) + "\n\n")
        f.write("Totals:\n")
        f.write(f"  Total principal = {fmt(total_principal)}\n")
        f.write(f"  Total repayment = {fmt(total_payment)}\n")
        f.write(f"  Total interest = {fmt(total_interest)}\n\n")
        f.write("b_i,T = 0 confirmation:\n")
        for i in debt_ids:
            f.write(f"  Debt {i}: balance at month {T} = {fmt(sched[(i, T)][2])}\n")
        f.write("\nSelf-checks:\n")
        f.write(f"  budget (sum p_i,t <= M_t for all t): {'PASS' if budget_ok else 'FAIL'}\n")
        f.write(f"  non-negative balances (b_i,t >= 0): {'PASS' if balance_ok else 'FAIL'}\n")
        f.write(f"  total payment == principal + interest: {'PASS' if identity_ok else 'FAIL'} (diff={diff:.3e})\n")
    run_log_lines.append(f"wrote: {sum_path.name}")

    # run_log.txt
    rl_path = OUTPUTS / "run_log.txt"
    with rl_path.open("w") as f:
        f.write("\n".join(run_log_lines) + "\n")
    run_log_lines.append(f"wrote: {rl_path.name}")

    log("Done.")
    log(f"  C*={fmt(c_star)}, r*={r_star}, total_interest={fmt(total_interest)}")
    log(f"  outputs written to {OUTPUTS}")


if __name__ == "__main__":
    main()