"""스키마 이전은 프로세스당 DB 파일당 한 번 — 매니저 탭 칸 동시 요청이 같은 ALTER 를 겹쳐 실행하던 회귀 방지"""
import sqlite3
import threading
import unittest

from app import db
from tests.support import temp_db_path

THREADS = 8


def columns(path, table):
    raw = sqlite3.connect(path)
    try:
        return {row[1] for row in raw.execute(f"PRAGMA table_info({table})")}
    finally:
        raw.close()


def drop_column(path, table, column):
    """다른 버전 서버가 컬럼을 지운 상황 흉내"""
    raw = sqlite3.connect(path)
    raw.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    raw.commit()
    raw.close()


def connect_together(path):
    """같은 순간에 connect() 를 여러 스레드에서 → 난 예외 목록"""
    gate = threading.Barrier(THREADS)
    errors = []

    def work():
        gate.wait()
        try:
            db.connect(path).close()
        except Exception as error:  # 동시 이전 충돌을 그대로 모은다
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return errors


class MigrateOnceTest(unittest.TestCase):
    def setUp(self):
        self.path = temp_db_path()
        db.connect(self.path).close()

    def test_new_process_migrates_once_under_concurrent_requests(self):
        drop_column(self.path, "todos", "cwd")
        db._MIGRATED.clear()  # 새로 뜬 서버 프로세스
        self.assertEqual(connect_together(self.path), [])
        self.assertIn("cwd", columns(self.path, "todos"))

    def test_running_process_does_not_rerun_migration_per_request(self):
        drop_column(self.path, "todos", "cwd")
        self.assertEqual(connect_together(self.path), [])
        self.assertNotIn("cwd", columns(self.path, "todos"))


if __name__ == "__main__":
    unittest.main()
