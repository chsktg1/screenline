# ScreenLine

A sanctions and watchlist screening service for enterprise compliance review,
built for the BNY Senior Specialist Full-Stack Engineer, Enterprise Compliance
role (Java / Spring Boot / Angular / TypeScript / microservices / REST / CI/CD /
Python). This implementation is a Python reference version of that kind of
backend service: a screening REST API with a review-case queue, a strict case
state machine, and a full audit trail.

Python 3 standard library only — no third-party packages.

## What it does

- **Watchlist loading** — entries with `name`, `aliases`, `list_type`
  (sanctions / watchlist / pep) and `country`, stored in SQLite.
- **Name screening** — a party name is normalized (case, accents, punctuation,
  whitespace) and scored 0–100 against every watchlist name and alias:
  - exact match: 100
  - exact alias match: 100 (`match_type: alias`)
  - token reordering (`Smith John` vs `John Smith`): 95
  - fuzzy: Levenshtein edit distance implemented from scratch, combined over
    the raw string, the token-sorted string, and per-token similarity
- **Configurable threshold** (default 80) — matches at or above it create a
  review case. Screening is deterministic: same input and data always produce
  the same scores, in the same order.
- **Review queue state machine** — `open -> in_review -> cleared | escalated`.
  Any other transition (e.g. `open -> cleared`, or anything out of a terminal
  state) is rejected (`InvalidTransition` in code, HTTP 409 via the API).
- **Audit trail** — case creation and every decision are recorded in order
  with reviewer, reason, and the from/to status.

## Run

```bash
cd ~/workspace/wave-fortune500-2026-12-02/projects/screenline
python3 -m screenline.server   # listens on http://127.0.0.1:8000, loads sample data
```

## API

| Method | Path | Body / params | Notes |
|---|---|---|---|
| POST | `/screen` | `{"name": "John Smith", "threshold": 80}` (threshold optional) | Returns matches; each match includes its new `case_id` |
| GET | `/cases` | `?status=open` (optional) | Lists review cases |
| POST | `/cases/{id}/decision` | `{"decision": "in_review"\|"cleared"\|"escalated", "reviewer": "...", "reason": "..."}` | 409 on an invalid transition, 404 on unknown case |
| GET | `/audit` | `?case_id=N` (optional) | Audit records in recorded order |
| GET | `/health` | | `{"status": "ok"}` |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

10 tests, all passing: exact match scores 100, alias match found, fuzzy typo
match above threshold, unrelated name below threshold (and creates no case),
token reorder matches, Levenshtein sanity, case state machine enforced,
audit trail complete and ordered, screening deterministic, and an end-to-end
HTTP API test (screen → cases → decision incl. a 409 → audit).

## Layout

```
screenline/
  matching.py   normalization + Levenshtein + scoring
  store.py      SQLite store, state machine, audit trail
  service.py    screening orchestration + sample-data loading
  server.py     http.server REST API
data/sample_watchlist.json   synthetic sample watchlist
tests/test_screenline.py
```

## Honest limits

- **Sample watchlist data is synthetic.** The 5 entries in
  `data/sample_watchlist.json` are invented for testing. There is **no real
  OFAC, EU, UN, or any other official sanctions data** in this project, and
  nothing here should be used for real compliance decisions.
- **Matching is name-only.** No date of birth, address, ID numbers, phonetics
  (no Soundex/Metaphone), transliteration beyond accent stripping, or entity
  resolution — all of which a production screening system would need.
- Fuzzy scoring is a simple Levenshtein similarity blend; it will miss some
  real variants and can score short names coarsely.
- **SQLite storage**, single-file and single-process friendly; no auth, no
  TLS, no pagination, no multi-user concurrency controls beyond a write lock.
  A production service would sit behind authenticated, audited infrastructure
  (the target role's Java/Spring Boot/Angular stack, for example).
- Cases are created for every match at/above threshold, including repeat
  screenings of the same name — no deduplication.
