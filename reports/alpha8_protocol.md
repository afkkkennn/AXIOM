# Alpha.8 prospective research protocol

Baseline snapshot: 47/77 live winners (61.04%); margin MAE 9.61, total MAE 17.19. Historical alpha.6 winner accuracy 68.54% is not the live result. No wagering or market superiority claim.

## Candidate
- Recency-weighted ridge margin model, with short-term net-rating change, venue form and offense/defense matchup.
- Total regression includes estimated pace, combined offensive/opposing defensive efficiency, rolling total and rest.
- Train through season ending 2025, calibrate only on season ending 2026. The consumed 2026 holdout is not a new test; no accuracy gain claimed.
- Matched control and challenger share cutoff and inputs. Neither uses same-day results or verified injury effects.
- Keep alpha.6 as champion. Run opt-in only: python -m axiom.live --shadow (preview); python -m axiom.live --shadow --record (prospective ledger). Then python -m axiom.settle after verified finals.
- Record separately versioned forecasts; never backfill as live.

## Acceptance
Run python -m pytest -q. For promotion, collect at least 300 new matched games across at least 30 distinct dates; use date-cluster bootstrap confidence interval of challenger minus control log loss, with upper bound below zero. Require Brier no worse, report accuracy, margin and total MAE and coverage; do not promote a totals model separately without lower paired total MAE and prospective uncertainty assessment. No optional stopping: evaluate promotion at predeclared sample milestone. Any model tuning starts a new version and prospective period.

## Pending work
Official injury feed and rotation validation remain separate alpha.7 research; no injury model promoted. Improve actual game availability, schedule-aware fatigue, data cutoff timestamps, atomic paired writes, timestamped matched market evaluation, and player appearance/minutes and prop threshold calibration. Data coverage and sources must be checked before claims. No automatic scheduled deployment in this branch.

## Operational research extension
- Isolated `tracking/alpha8/` ledgers; default production ledger is not touched by the research workflow. The research runner first executes the full test suite. No automatic model promotion.
- Rotation: historical participation and conditional minutes, cap-constrained 240-minute scenarios, fresh archived injury reports, explicit skipped scenarios and noncausal production proxy. The proxy is not a learned team-margin adjustment; do not inject it into production.
- Player threshold probabilities: fixed integer thresholds, 2025 residuals and 2026 isotonic calibration, prospective appearance-conditional settlement. The rotation model remains separate to avoid using an incompatible calibration. No DNP-as-zero inference.
- Market: optional `tracking/alpha8/market_quotes.csv`, paired moneyline quotes with game ID, bookmaker, provenance URL and pre-forecast UTC timestamps. No live feed credentials provided; no claim of verified quote origin or edge. Spread, total and prop market comparison remain pending.
- Run `python -m pytest -q` before collecting. A scheduled workflow must be present on the default branch to run automatically; the draft PR is not a deployment of the experimental model.
