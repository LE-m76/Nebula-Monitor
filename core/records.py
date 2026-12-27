"""Local SQLite history. Each operation owns its connection, safe across worker threads."""
import csv
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from core.config import _config_dir


@contextmanager
def connect():
    db = sqlite3.connect(os.path.join(_config_dir(), "history.sqlite3"), timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS samples (time REAL PRIMARY KEY, cpu REAL, memory REAL, gpu REAL, upload REAL, download REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS cleanings (time REAL, kind TEXT, freed INTEGER, detail TEXT)")
    try:
        with db:
            yield db
    finally:
        db.close()


_last_prune = -1e9


def record_sample(data):
    gpu, io = data.get("gpu"), data.get("io")
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)", (
            time.time(), data["cpu"].percent, data["mem"].percent,
            getattr(gpu, "utilization", None), getattr(io, "net_up_bps", 0), getattr(io, "net_down_bps", 0)))
        # 过期数据每 10 分钟清一次即可，不必每次写入都扫描
        global _last_prune
        if time.monotonic() - _last_prune >= 600:
            db.execute("DELETE FROM samples WHERE time < ?", (time.time()-7*86400,))
            _last_prune = time.monotonic()


def record_clean(kind, result):
    with connect() as db:
        db.execute("INSERT INTO cleanings VALUES (?,?,?,?)", (time.time(), kind,
                   int(result.get("freed_bytes", 0)), json.dumps(result, ensure_ascii=False, default=str)))
        db.execute("DELETE FROM cleanings WHERE rowid NOT IN (SELECT rowid FROM cleanings ORDER BY time DESC LIMIT 1000)")


def samples(hours=1):
    with connect() as db:
        return db.execute("SELECT * FROM samples WHERE time >= ? ORDER BY time", (time.time()-hours*3600,)).fetchall()


def cleanings():
    with connect() as db:
        return db.execute("SELECT * FROM cleanings ORDER BY time DESC LIMIT 1000").fetchall()


def export_csv(path, headers, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
