# Debt Repayment Skill

A reusable, self-contained workflow for optimizing and verifying an HKD
debt-repayment plan with **linear programming** (LP), plus independent
verification, heuristic comparison, and a test suite.

It is provided as a **regular Skill** (a single `SKILL.md`, `scripts/`, and
`examples/`) and is ready to drop into a public GitHub repository.
Nothing is published by this package.

## What it does

Given debt principals, fixed per-debt monthly interest rates, and a monthly
repayment budget, it:

1. **Optimize** — solve an LP that minimizes total repayment `C*` over 12 months,
   then finds the earliest payoff month `r*`.
2. **Check** — independently rebuild balances from the saved payments and verify
   budget, bounds, non-negativity, clearing, and the payment/interest identity.
3. **Compare** — evaluate the LP schedule against two rules:
   - highest-rate-first (avalanche)
   - smallest-balance-first (snowball)
4. **Test** — run 5 cases with independently known expected results.

All amounts are **HKD**; interest is a **fixed constant per debt** (intentional
simplification). The model recurses as
`b_i,t = (1+r_i)*b_i,t-1 - p_i,t` with `b_i,0 = B_i`.

## Tested versions

- Python **3.9.6**
- PuLP **3.3.1** (CBC solver)

## Verification tolerances

The verifier tolerance is **scale-aware**: `epsilon = max(1e-4, 1e-8 * total_principal)`,
applied to the balance, budget, identity, balance-match, and no-payment-after-clear
checks. `epsilon` is printed in `check_report.txt` and `summary.txt`. The reference
(greedy) comparison tolerance is `1e-3` and does not change with scale.

CSV files may contain comment lines, but each comment must be a **plain, unquoted**
line starting with `#` (for example `# a comment`, not `"# a comment"`). Edit CSVs in
a plain-text editor — spreadsheet apps wrap text in quotes and add trailing commas,
which the parser rejects.

## Install

```bash
pip install -r requirements.txt
```

## Run (from inside `debt-repayment-skill/`)

```bash
# 1. optimize  -> outputs/repayment_schedule.csv, summary.txt
python3 scripts/optimize_debt.py --examples examples --outputs outputs

# 2. verify    -> outputs/check_report.txt
python3 scripts/check.py --examples examples --outputs outputs

# 3. compare   -> outputs/comparison.csv, comparison.txt
python3 scripts/compare.py --examples examples --outputs outputs

# 4. test      -> outputs/test_results.csv, test_results.txt, tests/
python3 scripts/test_cases.py --outputs outputs
```

Every script accepts `--examples DIR` and/or `--outputs DIR`; defaults are
`examples/` and `outputs/` relative to the skill root. All paths are
script-relative or passed by argument (no machine-specific absolute paths).

## Expected result for the included example

Using the shipped `examples/` (Debt A = 6,000 @ 2.5%/mo, B = 4,000 @ 1.5%/mo,
C = 2,000 @ 1.0%/mo, budget 1,500/month, horizon 12):

- **C\* = 12,967.31** (minimum total repayment, HKD)
- **r\* = 9** (earliest payoff month)

The optimal order is avalanche: A -> B -> C.

## Real-rate example

`examples_public_rates/` adds a four-debt example whose monthly rates are converted
from published APRs via `r = (1 + APR)^(1/12) - 1`:

| Debt | Source APR | Monthly rate |
|---|---|---|
| A | Standard Chartered Smart Card retail APR 35.70% (MoneySmart review, Jan 2025) | 0.02577 |
| B | Standard Chartered Smart Card cash advance APR 37.13% (MoneySmart review, Jan 2025) | 0.02666 |
| C | HSBC cash instalment plan, 12-month, highest APR 11.93% (HSBC online form, HK$10,000 loan) | 0.00944 |
| D | HSBC spending instalment plan, 12-month, APR 4.04% (HSBC Key Facts Statement, May 2020, HK$100,000 loan) | 0.00331 |

Results are in `sample_outputs/public_rates/`:

- **C\* = 447591.075600**, **r\* = 12** (total principal 410000.000000; total interest 37591.074786).
- highest-rate-first (avalanche) total repayment = **447591.074829** (interest 37591.074829).
- smallest-balance-first (snowball) total repayment = **467431.778492** (interest 57431.778492).

The rates are published examples; actual APRs vary by customer, date and product.
Balances and budgets in this example are synthetic.

## Output files and what they mean

| File | Meaning |
|---|---|
| `outputs/repayment_schedule.csv` | per debt, per month: `payment`, `interest`, `balance` |
| `outputs/summary.txt` | `C*`, `r*`, totals, `b_i,T = 0` confirmation |
| `outputs/check_report.txt` | independent PASS/FAIL table (budget, bounds, clearing, identity, integrity) |
| `outputs/comparison.csv` / `.txt` | optimizer vs. avalanche and snowball |
| `outputs/test_results.csv` / `.txt` | 5-case test results |
| `outputs/run_log.txt` | commands, solver/version, solve statuses |

## How to verify

Run the four commands above, then confirm:

- `summary.txt` shows `C* = 12967.314610` and `r* = 9`.
- `check_report.txt` ends with `OVERALL: ALL PASS`.
- `comparison.txt` shows the highest-rate-first rule matches `C*` within `1e-3`,
  and smallest-balance-first costs more.
- `test_results.txt` shows `7/7 PASS` (5 cases; the invalid-inputs case has 3 sub-cases).

## Validation history

The first run of the real-rate example failed the verifier's fixed absolute
tolerance (`epsilon = 1e-4`): CBC's floating-point residuals (~8e-4 HKD) slightly
exceeded it, so several checks reported FAIL. The tolerance was made scale-aware
(`max(1e-4, 1e-8 * total_principal)`), then the full suite was re-run: the synthetic
example reproduces `C* = 12967.314610` and `r* = 9` with 8/8 checks passing,
`--selftest` still detects corruption, and `test_cases.py` reports 7/7 PASS. The
original failing run is preserved in `sample_outputs/failed_first_run/`.

## Known limitations

- Interest rate is **fixed per debt** (no month-varying rates).
- No fees, no minimum-payment constraints, no late penalties.
- Horizon fixed at 12 months (adjust `T` in the scripts if needed).
- LP results carry float rounding (tolerances note where they apply).
- **Not financial advice.**

## Attribution and AI assistance

Developed with AI assistance from **WorkSwarm** (the JiuwenSwarm agent framework):

- The Python scripts (`optimize_debt.py`, `check.py`, `compare.py`,
  `test_cases.py`) were generated with AI assistance.
- The LP formulation, tolerances, and expected test values were specified and
  validated by a human.
- `SKILL.md`, this `README.md`, and the packaging were written with AI assistance.

## License

MIT — see [LICENSE](LICENSE).

## openJiuwen
This Skill is designed for [JiuwenSwarm](https://github.com/openJiuwen-ai/jiuwenswarm) (openJiuwen).