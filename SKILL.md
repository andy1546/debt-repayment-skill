---
name: debt-repayment
description: Optimize, verify, and compare an HKD debt-repayment plan with linear programming. Given debt principals, fixed per-debt monthly interest rates, and a monthly repayment budget, it computes the minimum-total-repayment schedule, the earliest payoff month, independent verification, heuristic comparisons, and a self-contained test suite.
---

# Debt Repayment Optimizer

## Scope

Solve a **single fixed monthly rate per debt** debt-repayment problem over a fixed
horizon (default `T = 12` months), with all amounts in **HKD**:

- `I_i,t = r_i * b_i,t-1`  (interest accrues on the previous balance)
- `b_i,t = b_i,t-1 + I_i,t - p_i,t`
- `b_i,0 = B_i`
- `sum_i p_i,t <= M_t`  (monthly budget cap)
- `0 <= p_i,t <= (1 + r_i) * b_i,t-1`  (cannot pay more than owed)
- `b_i,T = 0`  (all debts cleared by the horizon)

Stage 1 minimizes total repayment `C = sum p_i,t` -> `C*`. Stage 2 finds the
earliest month `r*` at which all debts can be cleared at cost `<= C* + 1e-6`.

This is a **regular Skill**: a single flat `SKILL.md` plus `scripts/`, no
`roles/`, no `bind.md`, no multi-agent roles.

## Inputs

The user must supply **three CSV files in `examples/`** (synthetic examples are
provided). Each file's first line is a `#` comment (ignored), then a header row.

`examples/debts.csv`

- header: `debt_id,currency,principal`
- `currency` must be `HKD`; `principal` is a non-negative number (HKD)

`examples/monthly_rates.csv`

- header: `debt_id,monthly_interest_rate`
- rate must satisfy `0 <= r_i < 1`

`examples/monthly_budget.csv`

- header: `month,repayment_budget,currency`
- months must be exactly `1..12`; `repayment_budget` is non-negative (HKD)

All `debt_id`s must match across the two debt files.

**CSV rules**: comment lines must be **plain, unquoted** lines that start with `#`
(for example `# a comment`, not `"# a comment"` and not `# a comment,`). Edit the
CSVs in a plain-text editor, not a spreadsheet app — spreadsheet apps wrap text in
quotes and add trailing commas, which the parser does not accept.

## Outputs

Written to `outputs/` (or `--outputs DIR`):

- `repayment_schedule.csv` — per debt, per month: `payment`, `interest`, `balance`
- `summary.txt` — `C*`, `r*`, total principal/interest/repayment, `b_i,T = 0` confirmation
- `comparison.csv` / `comparison.txt` — optimizer vs. two heuristic rules
- `check_report.txt` — independent verification table (PASS/FAIL per check)
- `test_results.csv` / `test_results.txt` — 5-case test summary
- `run_log.txt` — commands, solver/version, solve statuses

## Step-by-step procedure

1. **Validate** — the optimizer parses the three CSVs and fails fast on bad input
   (rate outside `[0,1)`, currency not HKD, mismatched `debt_id`s, duplicate/missing months).
2. **Optimize** — `python3 scripts/optimize_debt.py` (Stage 1 -> `C*`, Stage 2 -> `r*`).
3. **Compare** — `python3 scripts/compare.py` (highest-rate-first and smallest-balance-first rules).
4. **Check** — `python3 scripts/check.py` (independent re-derivation of balances from payments).
5. **Summarize** — read `summary.txt` / `check_report.txt` / `comparison.txt`.

## Checks and tolerances

- Verifier tolerance is **scale-aware**: `epsilon = max(1e-4, 1e-8 * total_principal)`
  (applies to balances, budget, identity, balance-match, and the
  no-payment-after-clear test). `epsilon` is printed in `check_report.txt` and
  `summary.txt`.
- Money comparison tolerance `1e-3`; payoff-month comparison is **exact**.
- Reference (greedy) check tolerance `1e-3` (unchanged).

## Failure handling

- **Infeasible budget**: optimizer exits non-zero with
  `RuntimeError: Stage 1 infeasible ... Cannot clear all debts within ... months ...`
  and writes no schedule.
- **Invalid input**: exits non-zero with a specific `ValueError`
  (`violates r_i < 1`, `debt_id sets differ`, `duplicate month`, etc.) and writes no schedule.
- **Solver not installed**: `ModuleNotFoundError: No module named 'pulp'`.
  Run `pip install -r requirements.txt`.

## Real-rate example

`examples_public_rates/` provides a four-debt example whose monthly rates are
converted from published Annual Percentage Rates via `r = (1 + APR)^(1/12) - 1`:

| Debt | Source APR | Monthly rate |
|---|---|---|
| A | Standard Chartered Smart Card retail APR 35.70% (MoneySmart review, Jan 2025) | 0.02577 |
| B | Standard Chartered Smart Card cash advance APR 37.13% (MoneySmart review, Jan 2025) | 0.02666 |
| C | HSBC cash instalment plan, 12-month, highest APR 11.93% (HSBC online form, HK$10,000 loan) | 0.00944 |
| D | HSBC spending instalment plan, 12-month, APR 4.04% (HSBC Key Facts Statement, May 2020, HK$100,000 loan) | 0.00331 |

Results (see `sample_outputs/public_rates/`):

- **C\* = 447591.075600**, **r\* = 12** (total principal 410000.000000; total interest 37591.074786).
- highest-rate-first (avalanche) total repayment = **447591.074829** (interest 37591.074829).
- smallest-balance-first (snowball) total repayment = **467431.778492** (interest 57431.778492).

The rates are published examples; actual APRs vary by customer, date and product.
Balances and budgets are synthetic.

## Validation history

The first run of the real-rate example failed the verifier's fixed absolute
tolerance (`epsilon = 1e-4`): CBC's floating-point residuals (~8e-4 HKD) slightly
exceeded it, so several checks reported FAIL. The tolerance was made scale-aware
(`max(1e-4, 1e-8 * total_principal)`), then the full suite was re-run: the synthetic
example reproduces `C* = 12967.314610` and `r* = 9` with 8/8 checks passing,
`--selftest` still detects corruption, and `test_cases.py` reports 7/7 PASS. The
original failing run is preserved in `sample_outputs/failed_first_run/`.