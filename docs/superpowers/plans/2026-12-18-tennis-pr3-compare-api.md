# Tennis PR 3: market comparison, metrics and the read API — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Report how the stored forecasts did, alone and against each venue on the same matches, through GET-only routes that exist only when `TENNIS_ENABLED=1`.

**Architecture:** `compare.py` pairs each forecast with a venue quote taken at the forecast time and at the close; `report.py` turns stored rows into counts, scores, intervals and calibration; `api/tennis_routes.py` serves them. All pure over documents except the routes.

**Tech Stack:** Python 3.11, FastAPI router, `tennis.metrics`.

**Spec:** `docs/superpowers/specs/2026-12-17-tennis-forecasting-design.md`

## Global Constraints

- GET routes only, each with `operation_id`, `openapi_extra=mcp_policy("read")` and the session dependency.
- Mounted only when `TENNIS_ENABLED=1` (default 0). No route writes.
- A venue price is compared only on matches where that venue had a valid quote (spread ≤ 0.10, not crossed, not empty, market open) at most 15 minutes old at the forecast time.
- Empty samples report null, never zero. Provisional and final grades are counted apart.
- A fixture counts as skipped only when it has no issued forecast.

## Review Focus

1. A forecast with no quote, a stale quote or an invalid quote → left out of that venue's comparison and counted as missing.
2. A provisional grade later excluded (retirement) → leaves every score.
3. No graded forecasts at all → nulls and zero counts, no error.
4. A filter value that matches nothing, a bad date, a limit of 0 or 10,000 → empty page or 400, never a 500.
5. Routes absent when the switch is off.

### Task 1: compare.py
**Produces:** `at_forecast(forecast, quotes) -> {venue: quote}`, `at_close(forecast, quotes) -> {venue: quote}`, `summary(triples, timing) -> dict` where triples are `(forecast, grade, quotes)`.
- [ ] Tests (`test_tennis_compare.py`): quote picked is the latest valid one inside the window; later, stale and flagged quotes are ignored; per-venue block scores model and venue on identical matches; `both` block needs both venues; coverage and missing counts add up; empty input gives nulls. Fail, implement, pass, commit.

### Task 2: report.py and repository listing
**Produces:** `report.collect(repo, lo, hi) -> rows`, `report.select(rows, **filters)`, `report.build(rows) -> dict`; `Repository.models()`, `.grades(id)`, `.save_run(doc)`, `.runs()`, `.run(id)`; `python -m tennis.replay --save`.
- [ ] Tests (`test_tennis_report.py`): counts by status and skip reason; scores with Wilson interval; baselines on the same rows; excluded and pending kept out; filters; empty. Fail, implement, pass, commit.

### Task 3: API routes
**Produces:** `api/tennis_routes.build_router(current_user, repo=None, clock=None)` with `/tennis/health`, `/tennis/forecasts`, `/tennis/forecasts/{id}`, `/tennis/metrics`, `/tennis/models`, `/tennis/runs`, `/tennis/runs/{id}`; mounted in `api/main.py` under the switch.
- [ ] Tests (`test_tennis_routes.py`): every route is GET with an operation id and read policy; unauthenticated → 401; upcoming and results pages; detail; 404; bad parameters → 400; metrics shape; main.py mounts under the switch only. Fail, implement, pass, commit, push, draft PR, review.

## Rollback
Unset `TENNIS_ENABLED`. The routes are not registered.
