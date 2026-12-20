"""진행 지도 쓰기 트랜잭션"""
from contextlib import contextmanager

SAVEPOINT = "progress_write"


@contextmanager
def write(con):
    """BEGIN IMMEDIATE 트랜잭션. 이미 열린 트랜잭션 안이면 SAVEPOINT — 안쪽 실패는 안쪽만 되돌림"""
    if con.in_transaction:
        with _savepoint(con):
            yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise


@contextmanager
def _savepoint(con):
    con.execute(f"SAVEPOINT {SAVEPOINT}")
    try:
        yield
    except BaseException:
        con.execute(f"ROLLBACK TO {SAVEPOINT}")
        con.execute(f"RELEASE {SAVEPOINT}")
        raise
    con.execute(f"RELEASE {SAVEPOINT}")
