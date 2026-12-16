"""bin/schedule.py — JOBS 의 cron 줄·plist 변환, crontab 구역 교체 (세 레포 공통)"""
import importlib.util
import os
import plistlib
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("schedule", os.path.join(ROOT, "bin", "schedule.py"))
sch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sch)


class ScheduleTest(unittest.TestCase):
    def test_cron_times(self):
        cases = [({"every": 300}, "*/5 * * * * "), ({"every": 3600}, "0 * * * * "), ({"every": 7200}, "0 */2 * * * "),
                 ({"boot": True}, "@reboot "), ({"at": "09:30"}, "30 9 * * * "),
                 ({"at": "10:00", "weekdays": "1-5"}, "0 10 * * 1-5 ")]
        for when, head in cases:
            line = sch.cron_line("j", when, "echo hi")
            self.assertTrue(line.startswith(head + "PATH="), line)
            self.assertTrue(line.endswith("echo hi >> " + os.path.join(sch.LOGS, "j.log") + " 2>&1"), line)
        for bad in (90, 30, 5400):
            self.assertRaises(ValueError, sch.cron_line, "j", {"every": bad}, "x")

    def test_plist(self):
        p = sch.plist("j", {"every": 300}, "echo hi")
        self.assertEqual((p["Label"], p["StartInterval"], p["AbandonProcessGroup"]), (f"{sch.NAME}.j", 300, True))
        self.assertEqual((p["EnvironmentVariables"]["PATH"], p["WorkingDirectory"]), (sch.PATH, sch.REPO))
        self.assertEqual(p["StandardOutPath"], os.path.join(sch.LOGS, "j.log"))
        self.assertTrue(sch.plist("j", {"boot": True}, "x")["RunAtLoad"])
        self.assertEqual(sch.plist("j", {"at": "10:05", "weekdays": "1,3"}, "x")["StartCalendarInterval"],
                         [{"Hour": 10, "Minute": 5, "Weekday": 1}, {"Hour": 10, "Minute": 5, "Weekday": 3}])
        self.assertEqual(sch.plist("j", {"at": "10:05"}, "x")["StartCalendarInterval"], {"Hour": 10, "Minute": 5})

    def test_jobs_convert(self):
        for job in sch.JOBS:
            plistlib.dumps(sch.plist(*job))
            sch.cron_line(*job)

    def test_strip_keeps_other_blocks(self):
        legacy, sch.LEGACY = sch.LEGACY, ("old-job.sh",)
        try:
            text = "\n".join(["# BEGIN other-repo", "x", "# END other-repo", "*/5 * * * * bash /old/old-job.sh",
                              sch.BEGIN, "stale", sch.END, "mine"])
            self.assertEqual(sch.strip(text), "# BEGIN other-repo\nx\n# END other-repo\nmine")
        finally:
            sch.LEGACY = legacy


if __name__ == "__main__":
    unittest.main()
