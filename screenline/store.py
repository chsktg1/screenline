"""SQLite store for watchlist entries, review cases, and the audit trail."""
import json
import sqlite3
import threading
from datetime import datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Allowed case state transitions. Terminal states map to an empty set.
TRANSITIONS = {
    "open": {"in_review"},
    "in_review": {"cleared", "escalated"},
    "cleared": set(),
    "escalated": set(),
}


class InvalidTransition(Exception):
    pass


class Store:
    def __init__(self, db_path=":memory:"):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self):
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watchlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    aliases TEXT NOT NULL DEFAULT '[]',
                    list_type TEXT NOT NULL,
                    country TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    party_name TEXT NOT NULL,
                    watchlist_id INTEGER NOT NULL,
                    matched_name TEXT NOT NULL,
                    match_type TEXT NOT NULL,
                    score REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL,
                    reviewer TEXT NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    from_status TEXT,
                    to_status TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    def close(self):
        with self._lock:
            self._conn.close()

    # --- watchlist -------------------------------------------------------
    def add_watchlist_entry(self, name, aliases=None, list_type="sanctions", country=""):
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO watchlist (name, aliases, list_type, country) VALUES (?,?,?,?)",
                (name, json.dumps(list(aliases or [])), list_type, country),
            )
            return cur.lastrowid

    def load_watchlist(self, entries):
        ids = []
        for e in entries:
            ids.append(
                self.add_watchlist_entry(
                    e["name"], e.get("aliases", []), e.get("list_type", "sanctions"), e.get("country", "")
                )
            )
        return ids

    def list_watchlist(self):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM watchlist ORDER BY id ASC").fetchall()
        return [self._entry_row(r) for r in rows]

    @staticmethod
    def _entry_row(r):
        return {
            "id": r["id"],
            "name": r["name"],
            "aliases": json.loads(r["aliases"]),
            "list_type": r["list_type"],
            "country": r["country"],
        }

    # --- cases -----------------------------------------------------------
    def create_case(self, party_name, watchlist_id, matched_name, match_type, score):
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO cases (party_name, watchlist_id, matched_name, match_type, score, status, created_at)"
                " VALUES (?,?,?,?,?,'open',?)",
                (party_name, watchlist_id, matched_name, match_type, score, _now()),
            )
            case_id = cur.lastrowid
            self._conn.execute(
                "INSERT INTO audit (case_id, reviewer, action, reason, from_status, to_status, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (case_id, "system", "case_created",
                 f"Screening match ({match_type}, score {score})", None, "open", _now()),
            )
            return case_id

    def get_case(self, case_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        return dict(row) if row else None

    def list_cases(self, status=None):
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM cases WHERE status=? ORDER BY id ASC", (status,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM cases ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

    def decide_case(self, case_id, decision, reviewer, reason=""):
        """
        Move a case to `decision` if the state machine allows it.
        Raises KeyError for an unknown case, InvalidTransition otherwise.
        Every accepted decision is written to the audit trail.
        """
        if not reviewer:
            raise ValueError("reviewer is required")
        with self._lock, self._conn:
            row = self._conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if row is None:
                raise KeyError(f"case {case_id} not found")
            current = row["status"]
            if decision not in TRANSITIONS.get(current, set()):
                raise InvalidTransition(
                    f"invalid transition: {current} -> {decision}"
                )
            self._conn.execute("UPDATE cases SET status=? WHERE id=?", (decision, case_id))
            self._conn.execute(
                "INSERT INTO audit (case_id, reviewer, action, reason, from_status, to_status, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (case_id, reviewer, "decision", reason or "", current, decision, _now()),
            )
        return self.get_case(case_id)

    # --- audit -----------------------------------------------------------
    def list_audit(self, case_id=None):
        with self._lock:
            if case_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM audit WHERE case_id=? ORDER BY id ASC", (case_id,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM audit ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]
