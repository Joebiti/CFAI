# CFAI 2.0 — Financial Planning and Investment Optimization

CFAI is an Ontario-focused academic financial planning application. It compares a baseline with alternative investment and cash-flow strategies from the client's starting age to their selected retirement age. It uses a deterministic financial and tax engine, hybrid NSGA-II multi-objective search, and independent Monte Carlo scenario evaluation.

**Academic prototype — fictional households only.** This is not financial advice, a tax-filing service, or a production wealth-management system.

## Features

- Six fictional demonstration households with precomputed strategy comparisons and annual financial trajectories.
- Guided profile creation, financial goals, risk preferences, and optional tax-slip JSON staging.
- Federal and Ontario tax modeling, registered and non-registered accounts, debt, property and constrained secured borrowing.
- Baseline versus alternative strategies: expected real after-tax retirement wealth, discounted income taxes and lower-tail wealth risk.
- Interactive optimization, progress reporting, cancellation and checkpoint-based recovery.
- Comparison, action plan, risk, and methodology views; downloadable JSON, CSV and HTML reports.

## Installation and launch

The original accepted Windows environment used Python 3.15.2 and the direct dependency versions in `requirements.txt`. This repository retains those pins; a clean-machine install must still be verified. No external services are needed for the normal workflow.

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe Launch_CFAI2.py
```

Alternatively, if the dependencies are already installed, run `python Launch_CFAI2.py`.

### macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python Launch_CFAI2.py
```

Open <http://127.0.0.1:8766/> if the browser does not open automatically. Stop the server with Ctrl+C. Use `--no-browser` to suppress browser opening, or `--port 8767` to change the local port.

## Demonstration

Choose a fictional case on Home, compare the available strategies, inspect its annual action plan and investment/risk charts, and download a report. The financially distressed case is intentionally diagnostic: the model does not guarantee an acceptable alternative. For a live demonstration, choose a fictional profile and run Preview; C2-05 has a short projection horizon. The interactive budgets are smaller than the original academic experiment and may not meet the independent confidence gate.

The optional external tax-slip parser is linked in the application and is not required. See [the JSON contract](documentation/CFAI2_Tax_Slip_JSON.md). Optional local Ollama explanations select verified statements; the application works without Ollama. Do not use real personal financial information.

## Repository layout

| Path | Purpose |
| --- | --- |
| `Launch_CFAI2.py` | Application entry point |
| `app_support.py` | Shared runtime helpers for case loading, model inputs and live job contracts |
| `release_d/` | Web server, intake, jobs, storage, report exports and UI assets |
| `release_d/tests/` | Focused functional regression tests |
| `runtime/financial_engine/core/` | Original tax, financial projection, optimization and scenario engine |
| `runtime/application/personal_planning/explain.py` | Local explanation helper |
| `release_b1_examples/` | Six fictional case inputs and their integrity metadata |
| `data/` | Final demo results and compact chart/methodology data used by the UI |
| `phase*_evidence/`, `release_*_evidence/`, `runtime/examples/` | Only model calibration and assumptions needed by the unchanged engine; historical paths retained for compatibility |
| `documentation/`, `resources/` | Tax-slip format and financial source attribution |
| `workspace/` | Generated at runtime; ignored by Git |

## Model and result provenance

The three historical experiment ZIPs are not included. Their previously computed chart summaries were materialized without rerunning the experiment; `data/final.json` is the original final aggregate, byte-for-byte. It contains six cases, 23 policies and 469 annual example records. The display retains historical methodology and source identifiers, but does not independently re-audit the excluded raw experiments. Live jobs fingerprint the packaged source and inputs separately from the frozen historical results. Existing checkpoints from the earlier package are not compatible with this packaging change. The full financial-engine source and its model inputs are unchanged.

Some retained calibration inputs have historical filenames such as `source_audit.json` and `boc_rate_audit.json`. Despite their names, these are read by the model for covariance/rate calibration and associated provenance hashes. They are not optional audit reports; removing or rewriting them would alter or break the simulation.

Expected wealth and downside risk are model-conditional, not guarantees. The annual example trajectory is one simulated path, not the expected annual forecast. The scope is fictional Ontario pre-retirement planning under the supplied 2026 assumptions, not complete Canadian tax or investment coverage.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Tests check storage, HTTP access, exports, frozen result reconciliation, distributions and case coverage. The Windows-specific abandoned mutex recovery test is skipped on other platforms. No large historical research reruns are required. The original package should be retained privately if academic reproducibility or the complete audit trail is needed.

## References

- Deb, K., Pratap, A., Agarwal, S., & Meyarivan, T. (2002). A fast and elitist multiobjective genetic algorithm: NSGA-II. https://doi.org/10.1109/4235.996017
- Financial parameter sources: [official source list](resources/CFAI_Official_Sources.csv).
- The Reports & Methodology page describes the supplied calibration and historical research context.
