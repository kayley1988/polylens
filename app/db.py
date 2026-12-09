"""SQLite 存取层。单机、无并发压力，直接用连接池最简实现。"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterable

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT DEFAULT 'text',
    lang TEXT DEFAULT 'en',
    created_at REAL
);

CREATE TABLE IF NOT EXISTS paras (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    lang TEXT,
    text TEXT NOT NULL,
    skip INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_paras_doc ON paras(doc_id, idx);

CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    parent_id TEXT,
    para_id TEXT,
    anchor TEXT,
    lang TEXT,
    question TEXT,
    answer TEXT,
    summary TEXT,
    audio_id TEXT,
    depth INTEGER DEFAULT 0,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_nodes_para ON nodes(para_id);
CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_id);

CREATE TABLE IF NOT EXISTS audios (
    id TEXT PRIMARY KEY,
    cache_key TEXT UNIQUE,
    path TEXT,
    duration REAL,
    created_at REAL
);

CREATE TABLE IF NOT EXISTS favs (
    id TEXT PRIMARY KEY,
    node_id TEXT,
    doc_id TEXT,
    term TEXT,
    lang TEXT,
    quote TEXT,
    explain TEXT,
    tags TEXT DEFAULT '',
    created_at REAL
);

CREATE TABLE IF NOT EXISTS usage (
    day TEXT PRIMARY KEY,
    in_tokens INTEGER DEFAULT 0,
    out_tokens INTEGER DEFAULT 0,
    calls INTEGER DEFAULT 0
);
"""


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def q(sql: str, args: Iterable[Any] = ()) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, tuple(args)).fetchall()]


def q1(sql: str, args: Iterable[Any] = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def ex(sql: str, args: Iterable[Any] = ()) -> None:
    with connect() as c:
        c.execute(sql, tuple(args))


def add_usage(in_tok: int, out_tok: int) -> None:
    day = time.strftime("%Y-%m-%d")
    with connect() as c:
        c.execute(
            "INSERT INTO usage(day,in_tokens,out_tokens,calls) VALUES(?,?,?,1) "
            "ON CONFLICT(day) DO UPDATE SET in_tokens=in_tokens+?, out_tokens=out_tokens+?, calls=calls+1",
            (day, in_tok, out_tok, in_tok, out_tok),
        )