"""Screening service: scores a party name against the watchlist and
creates a review case for every match at or above the threshold."""
import json
import os

from .matching import score_match, normalize
from .store import Store

DEFAULT_THRESHOLD = 80.0

_SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "sample_watchlist.json")


def load_sample_entries():
    with open(os.path.normpath(_SAMPLE), encoding="utf-8") as fh:
        return json.load(fh)


class ScreeningService:
    def __init__(self, store=None, threshold=DEFAULT_THRESHOLD):
        self.store = store if store is not None else Store()
        self.threshold = float(threshold)

    def load_watchlist(self, entries):
        return self.store.load_watchlist(entries)

    def load_sample_watchlist(self):
        return self.load_watchlist(load_sample_entries())

    def screen(self, party_name, threshold=None):
        """
        Screen one party name. Deterministic: results are sorted by
        score descending, then watchlist id ascending, and identical
        input always produces identical scores.
        Returns {"party_name", "threshold", "matches": [...]} where each
        match also carries the id of the review case created for it.
        """
        limit = self.threshold if threshold is None else float(threshold)
        matches = []
        for entry in self.store.list_watchlist():
            best_score, best_type, best_name = 0.0, "fuzzy", entry["name"]
            score, mtype = score_match(party_name, entry["name"])
            if score > best_score:
                best_score, best_type, best_name = score, mtype, entry["name"]
            for alias in entry["aliases"]:
                ascore, atype = score_match(party_name, alias)
                if normalize(party_name) == normalize(alias):
                    ascore, atype = 100.0, "alias"
                if ascore > best_score:
                    best_score, best_type, best_name = ascore, atype, alias
            if best_score >= limit:
                case_id = self.store.create_case(
                    party_name, entry["id"], best_name, best_type, best_score
                )
                matches.append(
                    {
                        "case_id": case_id,
                        "watchlist_id": entry["id"],
                        "matched_name": best_name,
                        "list_type": entry["list_type"],
                        "country": entry["country"],
                        "match_type": best_type,
                        "score": best_score,
                    }
                )
        matches.sort(key=lambda m: (-m["score"], m["watchlist_id"]))
        return {"party_name": party_name, "threshold": limit, "matches": matches}
