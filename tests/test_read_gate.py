"""읽기 관문 연결 — 행을 미리 꺼내도 기존 커서 사용법(순회·fetch·lastrowid·rowcount)이 그대로인지,
동시 읽기 스레드가 행마다 GIL 을 주고받지 않는지"""
import os
import sqlite3
import tempfile
import threading
import time
import unittest

from app import db

ROWS = 3000
THREADS = 5
# 관문 없으면 이 PC 에서 1초 넘게 걸리던 조건 — 넉넉히 잡아 느린 PC 에서도 흔들리지 않게
CONCURRENT_LIMIT_SEC = 0.5


class ReadGateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        con = db.connect(self.path)
        con.execute("CREATE TABLE nums(n INTEGER)")
        con.executemany("INSERT INTO nums(n) VALUES(?)", [(i,) for i in range(ROWS)])
        con.commit()
        con.close()

    def tearDown(self):
        self.dir.cleanup()

    def test_cursor_usage_unchanged(self):
        con = db.connect(self.path)
        self.assertIsInstance(con, db.GatedConnection)
        self.assertEqual(sum(row["n"] for row in con.execute("SELECT n FROM nums")), sum(range(ROWS)))
        cur = con.execute("SELECT n FROM nums ORDER BY n")
        self.assertEqual(cur.fetchone()["n"], 0)
        self.assertEqual([row["n"] for row in cur.fetchmany(2)], [1, 2])
        self.assertEqual(len(cur.fetchall()), ROWS - 3)
        self.assertIsNone(cur.fetchone())
        self.assertIsNone(con.execute("SELECT n FROM nums WHERE n=-1").fetchone())
        self.assertEqual(con.execute("SELECT n FROM nums").description[0][0], "n")
        inserted = con.execute("INSERT INTO nums(n) VALUES(?)", (-5,))
        self.assertEqual(inserted.rowcount, 1)
        self.assertTrue(inserted.lastrowid)
        self.assertEqual(con.execute("  with x AS (SELECT 1 AS v) SELECT v FROM x").fetchone()["v"], 1)
        self.assertEqual(con.execute("UPDATE nums SET n=n WHERE n BETWEEN 0 AND 9").rowcount, 10)
        con.rollback()
        con.close()

    def test_read_only_uses_gate(self):
        con = db.read_only(self.path)
        self.assertIsInstance(con.execute("SELECT 1 AS v"), db.GatedCursor)
        self.assertEqual(con.execute("SELECT count(*) AS c FROM nums").fetchone()["c"], ROWS)
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("INSERT INTO nums(n) VALUES(1)")
        con.close()

    def test_concurrent_reads_do_not_thrash(self):
        barrier = threading.Barrier(THREADS)
        spent = []

        def read():
            con = db.connect(self.path)
            barrier.wait()
            started = time.monotonic()
            con.execute("SELECT n FROM nums").fetchall()
            spent.append(time.monotonic() - started)
            con.close()

        workers = [threading.Thread(target=read) for _ in range(THREADS)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertLess(max(spent), CONCURRENT_LIMIT_SEC)


if __name__ == "__main__":
    unittest.main()
