"""bin/schedule.py — JOBS 를 cron 줄·plist 로 옮기고, crontab 은 우리 구역만 교체"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin"))
import schedule  # noqa: E402

OTHER = "# 손으로 쓴 줄\n0 1 * * * echo hi\n# BEGIN work-manager\n*/5 * * * * w\n# END work-manager"


class ScheduleTest(unittest.TestCase):
    def test_cron_when(self):
        self.assertEqual(schedule.cron_when({"boot": True}), "@reboot")
        self.assertEqual(schedule.cron_when({"every": 600}), "*/10 * * * *")
        self.assertEqual(schedule.cron_when({"every": 7200}), "0 */2 * * *")
        self.assertEqual(schedule.cron_when({"at": "09:30"}), "30 9 * * *")
        self.assertEqual(schedule.cron_when({"at": "10:00", "weekdays": "1-5"}), "0 10 * * 1-5")

    def test_plist(self):
        boot = schedule.plist("server", {"boot": True}, "x", "/r", "/r/l")
        self.assertEqual((boot["Label"], boot["RunAtLoad"], boot["WorkingDirectory"]),
                         ("work-dashboard.server", True, "/r"))
        self.assertTrue(boot["AbandonProcessGroup"])
        self.assertIn("/usr/bin", boot["EnvironmentVariables"]["PATH"])
        self.assertEqual(schedule.plist("g", {"every": 600}, "x")["StartInterval"], 600)
        self.assertEqual(schedule.plist("c", {"at": "09:30"}, "x")["StartCalendarInterval"],
                         {"Hour": 9, "Minute": 30})
        week = schedule.plist("j", {"at": "10:00", "weekdays": "1-5"}, "x")["StartCalendarInterval"]
        self.assertEqual([d["Weekday"] for d in week], [1, 2, 3, 4, 5])

    def test_strip_keeps_other_blocks(self):
        text = OTHER + "\n" + schedule.cron_block("/r", "/r/l") + "\n"
        self.assertEqual(schedule.strip(text), OTHER)


if __name__ == "__main__":
    unittest.main()
