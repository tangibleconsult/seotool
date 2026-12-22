"""Tests for the weekly scan scheduler in app.py. Run: python -m unittest discover -s tests      (network-free, no real waiting)"""

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
with mock.patch.dict(os.environ, {"DATA_DIR": tempfile.mkdtemp()}):  # app.py creates its data folders when imported
    import app  # noqa: E402

MONDAY = dt.datetime(2026, 12, 21, 7, 0)


class Stop(BaseException):
    pass


class WeeklyScans(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        sites, reports = os.path.join(self.tmp.name, "sites"), os.path.join(self.tmp.name, "reports")
        os.makedirs(sites)
        os.makedirs(reports)
        for p in (mock.patch.object(app, "SITES", sites), mock.patch.object(app, "REPORTS", reports),
                  mock.patch.object(app, "SECRETS", os.path.join(self.tmp.name, "secrets.json")),
                  mock.patch.dict(app.JOBS, clear=True), mock.patch("local_gbp_app.daily")):
            p.start()
            self.addCleanup(p.stop)
        app.QUEUE.clear()
        self.addCleanup(app.QUEUE.clear)
        self.host = app.new_site("https://example.com")  # weekly, Monday, 7:00

    def run_from(self, start, hours, finish):
        """Runs scheduler passes 5 minutes apart; finish(host, now) ends each scan. Returns the times scans started."""
        clock, started = [start], []

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0]

        def sleep(_seconds):
            while app.QUEUE:
                j = app.JOBS[app.QUEUE.popleft()]
                started.append(clock[0].strftime("%a %H:%M"))
                j["status"] = finish(j["host"], clock[0])
            clock[0] += dt.timedelta(minutes=5)
            if clock[0] >= start + dt.timedelta(hours=hours):
                raise Stop

        with mock.patch.object(app.dt, "datetime", Clock), mock.patch.object(app.time, "sleep", sleep):
            with self.assertRaises(Stop):
                app.scheduler()
        return started

    def succeed(self, host, now):
        os.makedirs(app.report_host_dir(host), exist_ok=True)
        with open(os.path.join(app.report_host_dir(host), "history.json"), "w") as f:
            json.dump([{"date": now.isoformat(timespec="minutes")}], f)
        return "done"

    def test_failing_site_is_tried_three_times_an_hour_apart(self):
        self.assertEqual(self.run_from(MONDAY, 24, lambda h, n: "error"), ["Mon 07:00", "Mon 08:00", "Mon 09:00"])

    def test_tries_start_over_the_next_week(self):
        self.run_from(MONDAY, 24, lambda h, n: "error")
        self.assertEqual(len(self.run_from(MONDAY + dt.timedelta(days=7), 24, lambda h, n: "error")), 3)

    def test_success_runs_once_and_a_retry_that_works_stops(self):
        self.assertEqual(self.run_from(MONDAY, 24, self.succeed), ["Mon 07:00"])
        results = iter(["error", None])
        got = self.run_from(MONDAY + dt.timedelta(days=7), 24, lambda h, n: next(results) or self.succeed(h, n))
        self.assertEqual(got, ["Mon 07:00", "Mon 08:00"])

    def test_running_scan_does_not_use_up_a_try(self):
        app.enqueue(self.host)
        self.assertFalse(app.weekly_try(self.host, MONDAY))
        app.JOBS.clear()
        self.assertTrue(app.weekly_try(self.host, MONDAY))


if __name__ == "__main__":
    unittest.main()
