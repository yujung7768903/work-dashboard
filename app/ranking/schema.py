"""todo_contexts·todo_rankings·todos.queue_pos"""

TABLES = """
CREATE TABLE IF NOT EXISTS todo_contexts(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  body TEXT NOT NULL CHECK (length(trim(body)) > 0),
  source TEXT NOT NULL CHECK (source IN ('user', 'manager', 'linker')),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS todo_contexts_todo ON todo_contexts(todo_id, created_at);
CREATE TABLE IF NOT EXISTS todo_rankings(
  id INTEGER PRIMARY KEY,
  todo_id INTEGER NOT NULL REFERENCES todos(id) ON DELETE CASCADE,
  priority INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 4),
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS todo_rankings_todo ON todo_rankings(todo_id, created_at);
"""
# 새 할일은 줄 맨 뒤
QUEUE_TAIL_TRIGGER = """CREATE TRIGGER IF NOT EXISTS todos_queue_tail AFTER INSERT ON todos
WHEN NEW.queue_pos IS NULL BEGIN
  UPDATE todos SET queue_pos = (SELECT COALESCE(MAX(queue_pos), 0) + 1 FROM todos) WHERE id = NEW.id;
END"""


def migrate(con):
    con.executescript(TABLES)
    columns = {row["name"] for row in con.execute("PRAGMA table_info(todos)")}
    if "queue_pos" not in columns:
        con.execute("ALTER TABLE todos ADD COLUMN queue_pos REAL")
        con.execute(
            "UPDATE todos SET queue_pos = (SELECT n FROM (SELECT id, ROW_NUMBER() OVER "
            "(ORDER BY priority DESC, created_at, id) AS n FROM todos) r WHERE r.id = todos.id)"
        )
    con.execute(QUEUE_TAIL_TRIGGER)
    con.commit()
