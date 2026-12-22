import sqlite3

connection = sqlite3.connect("cases.db")
connection.execute("""
    CREATE TABLE IF NOT EXISTS cases (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        error TEXT NOT NULL
    )
""")
connection.execute("""
    CREATE TABLE IF NOT EXISTS case_resolutions (
        case_id INTEGER PRIMARY KEY REFERENCES cases(id),
        note TEXT NOT NULL,
        verified_at TEXT,
        match_key TEXT
    )
""")
connection.execute("""
    CREATE INDEX IF NOT EXISTS case_match_index
    ON case_resolutions(match_key, verified_at DESC, case_id DESC)
    WHERE verified_at IS NOT NULL
""")
print("排障记录与修复方法表已就绪")
connection.close()