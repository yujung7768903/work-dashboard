"""cron.py — crontab 의 work-dashboard 구역만 교체"""
import unittest

import cron

OTHER = "# 손으로 쓴 줄\n0 1 * * * echo hi\n# BEGIN work-manager\n*/5 * * * * w\n# END work-manager"


class CronBlockTest(unittest.TestCase):
    def test_strip_keeps_others(self):
        text = OTHER + "\n" + cron.block("/r") + "\n"
        self.assertEqual(cron.strip(text), OTHER)

    def test_block_runs_from_root(self):
        lines = cron.block("/r").splitlines()
        self.assertEqual((lines[0], lines[-1]), (cron.BEGIN, cron.END))
        self.assertTrue(all(" cd /r && " in line for line in lines[1:-1]))


if __name__ == "__main__":
    unittest.main()
