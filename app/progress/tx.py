"""진행 지도 쓰기 트랜잭션"""
from contextlib import contextmanager


@contextmanager
def write(con):
    """BEGIN IMMEDIATE 트랜잭션. 이미 열린 트랜잭션 안이면 그 트랜잭션에 합류"""
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
