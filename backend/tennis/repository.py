"""The only module that reads or writes the tennis tables.

Forecasts, outcomes, grades, observations and model artifacts are written
once and never changed; corrections arrive as new revisions.
"""
from __future__ import annotations

LEASE_ID = "worker:lease"
HEALTH_ID = "worker:health"
TRADER_PREFIX = "trader:"
CHAMPION_ID = "pointer:champion"
TRACKED = ("scheduled_start", "status", "state", "tournament", "surface")


class Repository:
    def __init__(self, store=None):
        if store is None:
            from db import store as store          # the process-wide store
        self.s = store

    # fixtures -------------------------------------------------------------
    def fixture(self, key):
        return self.s.get("TennisFixtures", key)

    def upsert_fixture(self, doc: dict, now: str) -> dict:
        old = self.s.get("TennisFixtures", doc["id"])
        if old is None:
            new = {**doc, "history": []}
            self.s.insert("TennisFixtures", new, conflict="error")
            return new
        if old.get("settled") and not doc.get("settled"):
            doc = {**doc, "status": old["status"]}        # closed by the record or expired: a venue cannot reopen it
        was = {k: old.get(k) for k in TRACKED if k in doc and doc[k] != old.get(k)}
        new = {**old, **doc, "first_seen": old.get("first_seen"),
               "history": old.get("history", []) + ([{"at": now, "was": was}] if was else [])}
        if new != old:
            self.s.replace("TennisFixtures", doc["id"], new)
        return new

    def open_fixtures(self) -> list:
        return self.s.get_all("TennisFixtures", "open", index="status")

    def fixtures_between(self, lo: str, hi: str) -> list:
        return self.s.run(self.s.between("TennisFixtures", lo, hi, index="scheduled_start"))

    # forecasts ------------------------------------------------------------
    def insert_forecast(self, doc: dict) -> bool:
        return self.s.insert("TennisForecasts", doc, conflict="error").inserted == 1

    def forecast(self, forecast_id):
        return self.s.get("TennisForecasts", forecast_id)

    def forecasts_between(self, lo: str, hi: str) -> list:
        return self.s.run(self.s.between("TennisForecasts", lo, hi, index="scheduled_start"))

    # quotes ---------------------------------------------------------------
    def add_quote(self, doc: dict) -> bool:
        row = {**doc, "id": f"{doc['fixture_key']}:{doc['venue']}:{doc['observed_at']}"}
        return self.s.insert("TennisQuotes", row, conflict="error").inserted == 1

    def quotes(self, fixture_key) -> list:
        rows = self.s.get_all("TennisQuotes", fixture_key, index="fixture_key")
        return sorted(rows, key=lambda q: (q["observed_at"], q["venue"]))

    def prune_quotes(self, before: str) -> int:
        """Delete the quotes observed before ``before``, in one ranged delete; returns how many."""
        old = self.s.between("TennisQuotes", "", before, index="observed_at", left_bound="open")
        return int(self.s.delete("TennisQuotes", old)["deleted"] or 0)

    # outcomes and grades ----------------------------------------------------
    def _append(self, table: str, field: str, key, doc: dict) -> int:
        revision = len(self.s.get_all(table, key, index=field))
        while True:
            revision += 1
            row = {**doc, "id": f"{key}:{revision:04d}", field: key, "revision": revision}
            if self.s.insert(table, row, conflict="error").inserted == 1:
                return revision

    def _latest(self, table: str, field: str, key):
        rows = self.s.get_all(table, key, index=field)
        return max(rows, key=lambda r: r["revision"]) if rows else None

    def add_outcome(self, fixture_key, doc: dict) -> int:
        return self._append("TennisOutcomes", "fixture_key", fixture_key, doc)

    def outcomes(self, fixture_key) -> list:
        return sorted(self.s.get_all("TennisOutcomes", fixture_key, index="fixture_key"),
                      key=lambda r: r["revision"])

    def latest_outcome(self, fixture_key):
        return self._latest("TennisOutcomes", "fixture_key", fixture_key)

    def add_grade(self, forecast_id, doc: dict) -> int:
        return self._append("TennisGrades", "forecast_id", forecast_id, doc)

    def latest_grade(self, forecast_id):
        return self._latest("TennisGrades", "forecast_id", forecast_id)

    def grades(self, forecast_id) -> list:
        return sorted(self.s.get_all("TennisGrades", forecast_id, index="forecast_id"),
                      key=lambda r: r["revision"])

    # observations and aliases -------------------------------------------------
    def save_observation(self, doc: dict) -> bool:
        return self.s.insert("TennisObservations", doc, conflict="error").inserted == 1

    def observations(self, provider: str) -> list:
        return sorted(self.s.get_all("TennisObservations", provider, index="provider"),
                      key=lambda o: o["id"])

    def alias(self, provider: str, tour: str, key: str):
        return self.s.get("TennisAliases", f"{provider}:{tour}:{key}")

    def save_alias(self, doc: dict) -> None:
        row = {**doc, "id": f"{doc['provider']}:{doc['tour']}:{doc['key']}"}
        self.s.insert("TennisAliases", row, conflict="replace")

    def aliases(self, status: str) -> list:
        return self.s.get_all("TennisAliases", status, index="status")

    # models -----------------------------------------------------------------
    def model(self, model_id):
        return self.s.get("TennisModels", model_id)

    def save_model(self, doc: dict) -> None:
        old = self.s.get("TennisModels", doc["id"])
        if old is not None and old != doc:
            raise ValueError(f"model {doc['id']} already exists with different contents")
        if old is None:
            self.s.insert("TennisModels", doc, conflict="error")

    def models(self) -> list:
        return self.s.run(self.s.between("TennisModels", "", "\x7f"))

    # stored replay summaries ---------------------------------------------------
    def save_run(self, doc: dict) -> None:
        if not str(doc["id"]).startswith("replay:"):
            raise ValueError("run ids start with replay:")
        self.s.insert("TennisRuns", doc, conflict="error")

    def runs(self) -> list:
        return self.s.run(self.s.between("TennisRuns", "replay:", "replay;"))

    def run(self, run_id):
        return self.s.get("TennisRuns", run_id) if str(run_id).startswith("replay:") else None

    def champion(self):
        pointer = self.s.get("TennisRuns", CHAMPION_ID)
        return self.model(pointer["model_id"]) if pointer else None

    def set_champion(self, model_id: str, now: str, note: str | None = None) -> None:
        if self.model(model_id) is None:
            raise ValueError(f"no such model: {model_id}")
        old = self.s.get("TennisRuns", CHAMPION_ID) or {}
        past = old.get("history", []) + ([{"model_id": old["model_id"], "until": now}] if old else [])
        self.s.insert("TennisRuns", {"id": CHAMPION_ID, "model_id": model_id, "since": now,
                                     "note": note, "history": past}, conflict="replace")

    # paper trades (written only by tennis_trader) -------------------------------
    def insert_trade(self, doc: dict) -> bool:
        return self.s.insert("TennisTrades", doc, conflict="error").inserted == 1

    def trade(self, trade_id):
        return self.s.get("TennisTrades", trade_id)

    def update_trade(self, trade_id, patch: dict) -> dict:
        new = {**self.s.get("TennisTrades", trade_id), **patch}
        self.s.replace("TennisTrades", trade_id, new)
        return new

    def trades(self, instance_id) -> list:
        rows = self.s.get_all("TennisTrades", str(instance_id), index="instance_id")
        return sorted(rows, key=lambda t: (t["decided_at"], t["id"]))

    def open_trades(self, instance_id) -> list:
        return [t for t in self.trades(instance_id) if t.get("status") == "open"]

    def set_trader_health(self, instance_id, patch: dict) -> None:
        self.s.insert("TennisRuns", {"id": f"{TRADER_PREFIX}{instance_id}", **patch}, conflict="replace")

    def trader_health(self, instance_id) -> dict:
        row = dict(self.s.get("TennisRuns", f"{TRADER_PREFIX}{instance_id}") or {})
        row.pop("id", None)
        return row

    # worker lease and health --------------------------------------------------
    def acquire_lease(self, owner: str, now: float, ttl: float) -> bool:
        from db.store import P
        self.s.insert("TennisRuns", {"id": LEASE_ID, "token": None}, conflict="error")
        seen = self.s.get("TennisRuns", LEASE_ID) or {}
        if seen.get("owner") not in (None, owner) and seen.get("expires", 0) > now:
            return False
        token = seen.get("token")
        when = P.field("token").eq(token) if token else P.field("token").is_null()
        doc = {"id": LEASE_ID, "owner": owner, "expires": now + ttl, "token": f"{owner}:{now}"}
        return self.s.replace_if("TennisRuns", LEASE_ID, when=when, doc=doc) is not None

    def release_lease(self, owner: str) -> None:
        from db.store import P
        self.s.replace_if("TennisRuns", LEASE_ID, when=P.field("owner").eq(owner),
                          doc={"id": LEASE_ID, "token": None}, insert_if_absent=True)

    def set_health(self, patch: dict) -> None:
        self.s.insert("TennisRuns", {"id": HEALTH_ID, **patch}, conflict="update")

    def health(self) -> dict:
        row = dict(self.s.get("TennisRuns", HEALTH_ID) or {})
        row.pop("id", None)
        return row
