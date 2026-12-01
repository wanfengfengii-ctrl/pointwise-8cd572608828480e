import unittest

from tests.support import TuningCase, transfer


class GainTrialExamples(TuningCase):
    def trial(self, action, request_id, status=200, **parameters):
        return self.post("/gain-trial", status, hall="main", action=action,
                         request_id=request_id, **parameters)

    def trial_state(self):
        return self.get("/gain-trial", hall="main")

    def check_listening(self, left, right):
        self.assertEqual(self.listen(), {
            "hall": "main", "levels": {"L": left, "R": right}, "mix": [left + right],
        })

    def close_and_read(self):
        closed = self.post("/close", hall="main")
        return self.get("/report", hall="main", report_id=closed["report_id"])

    def test_discard_preserves_formal_set(self):
        self.open_hall()
        self.get("/gain-trial", 404, hall="main")
        opened = self.trial("begin", "trial", change=transfer())
        self.check_listening(4, 6)
        self.post("/close", 409, hall="main")
        onsite = self.manual("set-left", "L", 5)
        self.assertEqual(onsite["before"], {"L": 4, "R": 6})
        self.assertEqual(onsite["after"], {"L": 5, "R": 6})
        self.assertEqual(self.trial_state()["reference_levels"], {"L": 5, "R": 4})
        self.check_listening(5, 6)
        discarded = self.trial("discard", "end")
        self.assertEqual(discarded["status"], "discarded")
        self.assertEqual(discarded["before"], {"L": 5, "R": 6})
        self.assertEqual(discarded["after"], {"L": 5, "R": 4})
        self.check_listening(5, 4)
        report = self.close_and_read()
        self.assertEqual(report["operations"], [{**onsite, "origin": "manual"}])
        self.assertEqual(report["trial"]["receipts"], [opened, discarded])
        self.assertEqual(report["trial"]["formal_operations"], [{
            "sequence": onsite["sequence"], "reference_before": {"L": 6, "R": 4},
            "reference_after": {"L": 5, "R": 4},
        }])
        self.assertLess(opened["sequence"], onsite["sequence"])
        self.assertLess(onsite["sequence"], discarded["sequence"])
        self.stack.restart()
        self.assertEqual(self.trial("discard", "end"), discarded)
        self.assertEqual(self.trial("begin", "trial", change=transfer()), opened)
        self.trial("begin", "trial", 409, change=transfer(1))
        self.trial("keep", "competing", 409)
        self.assertEqual(self.get("/report", hall="main", report_id=report["report_id"]), report)

    def test_actual_only_rejection_survives_lost_reply(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        request = {"hall": "main", "request_id": "actual-only", "change": {
            **transfer(5), "source": "R", "target": "L",
        }}
        dropped = self.stack.proxy.arm("drop_after")
        self.assertEqual(self.post("/submit", **request)["status"], "pending")
        self.assertTrue(dropped.entered.is_set())
        self.check_listening(4, 6)
        self.stack.restart()
        rejected = self.get("/request", hall="main", request_id="actual-only")
        self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "trial_conflict"))
        self.assertEqual(self.trial_state()["reference_levels"], {"L": 6, "R": 4})
        out_of_range = self.post("/submit", hall="main", request_id="neither", change=transfer(7))
        self.assertEqual((out_of_range["status"], out_of_range["reason"]), ("rejected", "range_exceeded"))
        applied = self.post("/submit", hall="main", request_id="both", change=transfer(1))
        self.assertEqual(applied["before"], {"L": 4, "R": 6})
        self.assertEqual(applied["after"], {"L": 3, "R": 7})
        kept = self.trial("keep", "end")
        self.assertEqual(kept["status"], "kept")
        self.check_listening(3, 7)
        self.assertEqual(self.post("/submit", **request), rejected)
        self.post("/submit", 409, **{**request, "change": transfer(1)})
        report = self.close_and_read()
        self.assertEqual(report["operations"], [{**applied, "origin": "remote"}])
        self.assertEqual(report["trial"]["formal_operations"], [{
            "sequence": applied["sequence"], "reference_before": {"L": 6, "R": 4},
            "reference_after": {"L": 5, "R": 5},
        }])

    def test_reference_only_follows_published_policy(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        policy = self.trial_state()["policy"]
        request = {"hall": "main", "request_id": "reference-only", "change": transfer(5)}
        terminal = self.post("/submit", **request)
        if policy == "keep_trial":
            self.assertEqual((terminal["status"], terminal["reason"]), ("rejected", "trial_conflict"))
            self.assertEqual(self.trial_state()["status"], "active")
            self.check_listening(4, 6)
            self.trial("discard", "end")
            self.check_listening(6, 4)
            self.assertEqual(self.close_and_read()["operations"], [])
        else:
            self.assertEqual(policy, "apply_formal")
            self.assertEqual(terminal["status"], "applied")
            self.assertEqual(terminal["before"], {"L": 4, "R": 6})
            self.assertEqual(terminal["after"], {"L": 1, "R": 9})
            self.assertEqual(self.trial_state()["status"], "discarded")
            self.check_listening(1, 9)
            report = self.close_and_read()
            disposal = report["trial"]["receipts"][-1]
            self.assertEqual(disposal["trigger_request_id"], "reference-only")
            self.assertEqual(disposal["sequence"], terminal["sequence"])
            self.assertEqual(disposal["before"], {"L": 4, "R": 6})
            self.assertEqual(disposal["after"], {"L": 1, "R": 9})
        self.stack.restart()
        self.assertEqual(self.trial_state()["policy"], policy)
        self.assertEqual(self.post("/submit", **request), terminal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
