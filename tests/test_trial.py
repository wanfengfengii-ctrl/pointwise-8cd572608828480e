from tests.support import TuningCase, transfer


class TrialEdgeTests(TuningCase):
    def trial(self, action, request_id, status=200, **parameters):
        return self.post("/gain-trial", status, hall="main", action=action,
                         request_id=request_id, **parameters)

    def state(self):
        return self.get("/gain-trial", hall="main")

    def test_query_before_begin_and_unknown_hall(self):
        self.open_hall()
        self.assertEqual(self.get("/gain-trial", 404, hall="main"), {"error": "unknown_trial"})
        self.assertEqual(self.get("/gain-trial", 404, hall="other"), {"error": "unknown_trial"})
        self.trial("keep", "end", 404)
        self.trial("discard", "end", 404)

    def test_begin_validation_and_single_trial_limit(self):
        self.open_hall()
        # Out of range opening transfer is a 422 but a legal first trial remains possible.
        self.trial("begin", "bad", 422, change=transfer(7))
        # Opening a trial only accepts a positive transfer.
        self.trial("begin", "zero", 400, change=transfer(0))
        opened = self.trial("begin", "trial", change=transfer())
        self.assertEqual(opened["status"], "active")
        # Another opening attempt, even with a new id, conflicts.
        self.trial("begin", "other", 409, change=transfer())
        # A new disposal id that contradicts the settled outcome also conflicts.
        self.trial("keep", "keep-1")
        self.trial("discard", "discard-1", 409)
        # After settlement the hall query is still readable.
        self.assertEqual(self.state()["status"], "kept")

    def test_active_trial_blocks_close_and_replay_after_close(self):
        self.open_hall()
        opened = self.trial("begin", "trial", change=transfer())
        self.assertEqual(self.post("/close", 409, hall="main")["error"], "trial_active")
        discarded = self.trial("discard", "end")
        closed = self.post("/close", hall="main")
        # Replays work past closing with the same id and parameters.
        self.assertEqual(self.trial("discard", "end"), discarded)
        self.assertEqual(self.trial("begin", "trial", change=transfer()), opened)
        report = self.get("/report", hall="main", report_id=closed["report_id"])
        self.assertEqual(report["trial"]["receipts"], [opened, discarded])
        self.assertEqual(report["trial"]["formal_operations"], [])

    def test_keep_uses_actual_levels(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        self.check = self.listen()
        self.assertEqual(self.listen()["levels"], {"L": 4, "R": 6})
        kept = self.trial("keep", "end")
        self.assertEqual(kept["before"], {"L": 4, "R": 6})
        self.assertEqual(kept["after"], {"L": 4, "R": 6})
        self.assertEqual(self.state()["reference_levels"], {"L": 6, "R": 4})
        self.assertEqual(self.listen()["levels"], {"L": 4, "R": 6})

    def test_remote_conflict_rejection_is_replayable(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        request = {"hall": "main", "request_id": "actual-only",
                   "change": {**transfer(5), "source": "R", "target": "L"}}
        rejected = self.post("/submit", **request)
        self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "trial_conflict"))
        self.assertEqual(self.get("/request", hall="main", request_id="actual-only"), rejected)
        self.assertEqual(self.post("/submit", **request), rejected)
        # Reusing the id with different parameters is a 409.
        self.post("/submit", 409, **{**request, "change": transfer(1)})

    def test_both_legal_remote_advances_reference_and_then_discard_restores(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        applied = self.post("/submit", hall="main", request_id="both", change=transfer(1))
        self.assertEqual((applied["before"], applied["after"]),
                         ({"L": 4, "R": 6}, {"L": 3, "R": 7}))
        self.assertEqual(self.state()["reference_levels"], {"L": 5, "R": 5})
        self.trial("discard", "end")
        self.assertEqual(self.listen()["levels"], {"L": 5, "R": 5})
        report = self.get("/report", hall="main",
                          report_id=self.post("/close", hall="main")["report_id"])
        self.assertEqual(report["trial"]["formal_operations"], [{
            "sequence": applied["sequence"],
            "reference_before": {"L": 6, "R": 4},
            "reference_after": {"L": 5, "R": 5},
        }])
        self.assertEqual(report["operations"], [{**applied, "origin": "remote"}])

    def test_neither_legal_keeps_range_exceeded(self):
        self.open_hall()
        self.trial("begin", "trial", change=transfer())
        result = self.post("/submit", hall="main", request_id="neither", change=transfer(7))
        self.assertEqual((result["status"], result["reason"]), ("rejected", "range_exceeded"))
        self.assertEqual(self.listen()["levels"], {"L": 4, "R": 6})
        self.assertEqual(self.state()["reference_levels"], {"L": 6, "R": 4})
