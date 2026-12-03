import json
import sys
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenline.matching import levenshtein
from screenline.service import ScreeningService
from screenline.store import Store, InvalidTransition
from screenline.server import create_server


def make_service(threshold=80.0):
    service = ScreeningService(Store(), threshold=threshold)
    service.load_sample_watchlist()
    return service


class TestMatching(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def test_exact_match_scores_100(self):
        result = self.service.screen("John Smith")
        self.assertTrue(result["matches"])
        top = result["matches"][0]
        self.assertEqual(top["score"], 100.0)
        self.assertEqual(top["match_type"], "exact")

    def test_alias_match_found(self):
        result = self.service.screen("Johnny Smith")
        self.assertTrue(result["matches"])
        top = result["matches"][0]
        self.assertEqual(top["match_type"], "alias")
        self.assertGreaterEqual(top["score"], result["threshold"])

    def test_fuzzy_typo_match_above_threshold(self):
        result = self.service.screen("Jon Smith")  # missing 'h'
        self.assertTrue(result["matches"], "typo variant should match")
        self.assertGreaterEqual(result["matches"][0]["score"], result["threshold"])
        result2 = self.service.screen("Maria Gonzales")  # s/z typo
        self.assertTrue(result2["matches"])

    def test_unrelated_name_below_threshold(self):
        result = self.service.screen("Alice Wonderland")
        self.assertEqual(result["matches"], [])
        self.assertEqual(self.service.store.list_cases(), [])

    def test_token_reorder_matches(self):
        result = self.service.screen("Smith John")
        self.assertTrue(result["matches"])
        top = result["matches"][0]
        self.assertEqual(top["match_type"], "token_reorder")
        self.assertGreaterEqual(top["score"], result["threshold"])

    def test_levenshtein_basics(self):
        self.assertEqual(levenshtein("kitten", "sitting"), 3)
        self.assertEqual(levenshtein("", "abc"), 3)
        self.assertEqual(levenshtein("same", "same"), 0)

    def test_screening_is_deterministic(self):
        # Two fresh services over identical data must produce identical
        # scores/types/order (case ids aside, since each run creates cases).
        def run():
            svc = make_service()
            out = svc.screen("Smith Jon")  # reorder + typo
            return [(m["watchlist_id"], m["matched_name"], m["match_type"], m["score"])
                    for m in out["matches"]]
        self.assertEqual(run(), run())
        # Re-screening on the same service yields the same scores again.
        svc = make_service()
        first = [(m["matched_name"], m["score"]) for m in svc.screen("John Smith")["matches"]]
        second = [(m["matched_name"], m["score"]) for m in svc.screen("John Smith")["matches"]]
        self.assertEqual(first, second)


class TestCaseStateMachineAndAudit(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        result = self.service.screen("John Smith")
        self.case_id = result["matches"][0]["case_id"]
        self.store = self.service.store

    def test_case_state_machine_enforced(self):
        # open -> cleared directly is invalid (must go through in_review).
        with self.assertRaises(InvalidTransition):
            self.store.decide_case(self.case_id, "cleared", "rev1", "looks fine")
        self.assertEqual(self.store.get_case(self.case_id)["status"], "open")
        # open -> in_review -> cleared is the valid path.
        case = self.store.decide_case(self.case_id, "in_review", "rev1", "starting review")
        self.assertEqual(case["status"], "in_review")
        case = self.store.decide_case(self.case_id, "cleared", "rev1", "false positive")
        self.assertEqual(case["status"], "cleared")
        # Terminal state accepts no further transitions.
        with self.assertRaises(InvalidTransition):
            self.store.decide_case(self.case_id, "in_review", "rev1", "reopen attempt")
        # Escalation path on a second case.
        other = self.service.screen("Viktor Petrov")["matches"][0]["case_id"]
        self.store.decide_case(other, "in_review", "rev2", "checking")
        case = self.store.decide_case(other, "escalated", "rev2", "confirmed hit")
        self.assertEqual(case["status"], "escalated")

    def test_audit_trail_complete_and_ordered(self):
        self.store.decide_case(self.case_id, "in_review", "alice.reviewer", "starting review")
        self.store.decide_case(self.case_id, "escalated", "alice.reviewer", "confirmed sanctions hit")
        audit = self.store.list_audit(case_id=self.case_id)
        # Creation + both decisions, nothing missing.
        self.assertEqual(len(audit), 3)
        self.assertEqual([a["action"] for a in audit],
                         ["case_created", "decision", "decision"])
        # Strictly increasing ids = recorded order is preserved.
        ids = [a["id"] for a in audit]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(set(ids)), len(ids))
        # Reviewer + reason + transition recorded on each decision.
        self.assertEqual(audit[1]["reviewer"], "alice.reviewer")
        self.assertEqual(audit[1]["reason"], "starting review")
        self.assertEqual((audit[1]["from_status"], audit[1]["to_status"]), ("open", "in_review"))
        self.assertEqual(audit[2]["reason"], "confirmed sanctions hit")
        self.assertEqual((audit[2]["from_status"], audit[2]["to_status"]), ("in_review", "escalated"))


class TestHttpApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.service = create_server(port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_api_screen_cases_decision_audit(self):
        status, body = self._call("POST", "/screen", {"name": "John Smith"})
        self.assertEqual(status, 200)
        self.assertTrue(body["matches"])
        case_id = body["matches"][0]["case_id"]

        status, body = self._call("GET", "/cases")
        self.assertEqual(status, 200)
        self.assertTrue(any(c["id"] == case_id for c in body["cases"]))

        # Invalid direct clear is rejected over HTTP too.
        status, _ = self._call("POST", f"/cases/{case_id}/decision",
                                {"decision": "cleared", "reviewer": "bob", "reason": "x"})
        self.assertEqual(status, 409)

        status, body = self._call("POST", f"/cases/{case_id}/decision",
                                  {"decision": "in_review", "reviewer": "bob", "reason": "reviewing"})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "in_review")

        status, body = self._call("GET", f"/audit?case_id={case_id}")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(body["audit"]), 2)


if __name__ == "__main__":
    unittest.main()
