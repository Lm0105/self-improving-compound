#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""learnings.py — self-improving-compound 复盘教训写入引擎（D 线）。

支持 lessons_v2 + FTS5 全文检索（2026-08-16 升级）。
兼容 legacy mem_tree_chunks（source_kind='lesson'），自动路由至 lessons_v2。

CLI:
  learnings.py search <query> [--root R] [--limit N] [--type TYPE] [--fts]
  learnings.py log-learning   --summary S [--details D] [--pattern P] [--area A] [--next-action N] [--root R] [--force]
  learnings.py log-correction --summary S [--correct C] [--pattern P] [--area A] [--next-action N] [--root R] [--force]
  learnings.py log-error      --summary S [--details D] [--pattern P] [--area A] [--next-action N] [--root R] [--force]
  learnings.py log-feature    --summary S [--details D] [--area A]               [--next-action N] [--root R] [--force]
  learnings.py upgrade-schema [--root R]           # 升级 schema 至 v2（含 FTS5）
  learnings.py promote <id>                       # 晋升记录（pending → admitted）
  learnings.py archive <id>                        # 归档记录
  learnings.py stats                              # 统计信息
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import re
from datetime import datetime, timezone
from pathlib import Path


# ── schema ────────────────────────────────────────────────────────────────────

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS lessons_v2 (
    id                TEXT PRIMARY KEY,
    lesson_type       TEXT NOT NULL CHECK(lesson_type IN ('learning','correction','error','feature')),
    summary           TEXT NOT NULL,
    details           TEXT,
    pattern           TEXT,
    area              TEXT,
    source_id         TEXT,
    source_ref        TEXT,
    owner             TEXT NOT NULL DEFAULT 'reflection-compound',
    value_score       REAL NOT NULL DEFAULT 0.0,
    next_action       TEXT,
    timestamp_ms      INTEGER NOT NULL,
    time_range_start_ms INTEGER NOT NULL,
    time_range_end_ms   INTEGER NOT NULL,
    tags_json         TEXT NOT NULL DEFAULT '[]',
    content           TEXT NOT NULL,
    token_count       INTEGER NOT NULL,
    seq_in_source     INTEGER NOT NULL DEFAULT 0,
    created_at_ms     INTEGER NOT NULL,
    lifecycle_status  TEXT NOT NULL DEFAULT 'admitted'
        CHECK(lifecycle_status IN ('admitted','pending','archived','promoted'))
);

CREATE VIRTUAL TABLE IF NOT EXISTS lessons_fts USING fts5(
    id, lesson_type, summary, details, pattern, area, owner, tags_json, content,
    content='lessons_v2', content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS lessons_fts_insert AFTER INSERT ON lessons_v2 BEGIN
    INSERT INTO lessons_fts(rowid,id,lesson_type,summary,details,pattern,area,owner,tags_json,content)
    VALUES(new.rowid,new.id,new.lesson_type,new.summary,new.details,new.pattern,new.area,new.owner,new.tags_json,new.content);
END;

CREATE TRIGGER IF NOT EXISTS lessons_fts_delete AFTER DELETE ON lessons_v2 BEGIN
    INSERT INTO lessons_fts(lessons_fts,rowid,id,lesson_type,summary,details,pattern,area,owner,tags_json,content)
    VALUES('delete',old.rowid,old.id,old.lesson_type,old.summary,old.details,old.pattern,old.area,old.owner,old.tags_json,old.content);
END;

CREATE TRIGGER IF NOT EXISTS lessons_fts_update AFTER UPDATE ON lessons_v2 BEGIN
    INSERT INTO lessons_fts(lessons_fts,rowid,id,lesson_type,summary,details,pattern,area,owner,tags_json,content)
    VALUES('delete',old.rowid,old.id,old.lesson_type,old.summary,old.details,old.pattern,old.area,old.owner,old.tags_json,old.content);
    INSERT INTO lessons_fts(rowid,id,lesson_type,summary,details,pattern,area,owner,tags_json,content)
    VALUES(new.rowid,new.id,new.lesson_type,new.summary,new.details,new.pattern,new.area,new.owner,new.tags_json,new.content);
END;

CREATE INDEX IF NOT EXISTS idx_lessons_type     ON lessons_v2(lesson_type);
CREATE INDEX IF NOT EXISTS idx_lessons_pattern   ON lessons_v2(pattern);
CREATE INDEX IF NOT EXISTS idx_lessons_area     ON lessons_v2(area);
CREATE INDEX IF NOT EXISTS idx_lessons_ts       ON lessons_v2(timestamp_ms DESC);
CREATE INDEX IF NOT EXISTS idx_lessons_lifecycle ON lessons_v2(lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_lessons_value    ON lessons_v2(value_score DESC);

CREATE VIEW IF NOT EXISTS mem_tree_chunks AS SELECT * FROM lessons_v2;
"""


def resolve_db(root: Path) -> Path:
    candidates = [
        root / "learning" / "pipeline" / "learning" / "memory_tree" / "chunks.db",
        root / "learning" / "memory_tree" / "chunks.db",
        root / "memory_tree" / "chunks.db",
    ]
    for c in candidates:
        if c.exists():
            return c
    for db in root.rglob("chunks.db"):
        return db
    preferred = candidates[0]
    preferred.parent.mkdir(parents=True, exist_ok=True)
    return preferred


def open_db(root: Path) -> sqlite3.Connection:
    db = resolve_db(root)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # 确保 schema 存在
    conn.executescript(SCHEMA_V2)
    conn.commit()
    return conn


def fts5_escape(query: str) -> str:
    """将查询字符串转义为 FTS5 安全格式。
    FTS5 特殊字符：" ( ) * : ^ - +
    转义方式：包裹在双引号中（内部双引号用 \" 转义）。
    """
    # 包含特殊字符则整体加引号
    special = '"():*^-+'
    if any(c in query for c in special):
        # 内部双引号转义（极少出现）
        q = query.replace('"', '\\"')
        return f'"{q}"'
    return query


def now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def make_id(kind: str, source_id: str, seq: int, content: str) -> str:
    h = hashlib.sha256()
    h.update(kind.encode("utf-8")); h.update(b"\0")
    h.update(source_id.encode("utf-8")); h.update(b"\0")
    h.update(seq.to_bytes(8, "big")); h.update(b"\0")
    h.update(content.encode("utf-8"))
    return h.hexdigest()[:32]


def build_content(kind: str, summary: str, details, pattern, area, correct) -> str:
    lines = [f"# 复盘教训 · {kind}", "", f"**摘要**：{summary}"]
    if pattern: lines.append(f"**触发模式**：{pattern}")
    if area:   lines.append(f"**领域**：{area}")
    if details:
        lines += ["", "**详情**：", details]
    if correct:
        lines += ["", "**正确做法**：", correct]
    return "\n".join(lines)


def parse_legacy(content: str):
    summary = details = pattern = area = correct = ''
    for line in content.split('\n'):
        line = line.strip()
        if not line: continue
        if line.startswith('**摘要**') or line.startswith('**摘要**：'):
            summary = re.sub(r'\*\*.*?\*\*\s*', '', line).strip()
        elif line.startswith('**详情**') or line.startswith('**详情**：'):
            details = re.sub(r'\*\*.*?\*\*\s*', '', line).strip()
        elif line.startswith('**正确做法**') or line.startswith('**正确做法**：'):
            correct = re.sub(r'\*\*.*?\*\*\s*', '', line).strip()
        elif line.startswith('**触发模式**') or line.startswith('**触发模式**：'):
            pattern = re.sub(r'\*\*.*?\*\*\s*', '', line).strip()
        elif line.startswith('**领域**') or line.startswith('**领域**：'):
            area = re.sub(r'\*\*.*?\*\*\s*', '', line).strip()
    if not summary:
        for p in content.split('\n'):
            p = p.strip().lstrip('#* ')
            if p:
                summary = p; break
    return summary, details, pattern, area, correct


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_search(root: Path, query: str, limit: int, lesson_type: str, use_fts: bool):
    conn = open_db(root)
    params = []
    if use_fts:
        where_parts = ["lessons_fts MATCH ?"]
        params.append(fts5_escape(query))
    else:
        where_parts = ["content LIKE ?"]
        params.append(f"%{query}%")

    if lesson_type:
        where_parts.append("lesson_type = ?")
        params.append(lesson_type)

    where_parts.append("lifecycle_status != 'archived'")
    params.append(limit)
    sql_where = " AND ".join(where_parts)

    if use_fts:
        sql = """
            SELECT v.id, v.lesson_type, v.summary, v.pattern, v.area,
                   v.value_score, v.lifecycle_status, v.timestamp_ms,
                   snippet(lessons_fts, 2, '【', '】', '…', 32) as snippet
            FROM lessons_fts f
            JOIN lessons_v2 v ON v.id = f.id
            WHERE {}
            ORDER BY rank
            LIMIT ?
        """.format(sql_where)
        rows = conn.execute(sql, params).fetchall()
    else:
        sql = """
            SELECT id, lesson_type, summary, pattern, area,
                   value_score, lifecycle_status, timestamp_ms, content as snippet
            FROM lessons_v2
            WHERE {}
            ORDER BY timestamp_ms DESC
            LIMIT ?
        """.format(sql_where)
        rows = conn.execute(sql, params).fetchall()

    conn.close()
    if not rows:
        print(f"[search] 无匹配：{query}  {'(FTS5)' if use_fts else '(LIKE)'}")
        return 0
    print(f"[search] 找到 {len(rows)} 条匹配 {'(FTS5)' if use_fts else '(LIKE)'}：")
    for r in rows:
        ts = datetime.fromtimestamp(r['timestamp_ms']/1000, tz=timezone.utc).strftime('%Y-%m-%d')
        snippet = (r['snippet'] or r['summary'] or '')[:100].replace('\n',' ')
        print(f"  [{r['lesson_type']:12}] {r['id'][:12]}  score={r['value_score']:.1f}  {ts}  {snippet}")
    return 0


def cmd_log(root: Path, kind: str, summary: str, details, pattern, area,
            correct, next_action, force: bool) -> int:
    conn = open_db(root)
    if not force:
        existing = conn.execute(
            "SELECT id FROM lessons_v2 WHERE summary=? AND lifecycle_status!='archived' LIMIT 1",
            (summary,),
        ).fetchone()
        if existing:
            print(f"[log] 已存在相似记录 (id={existing['id'][:12]})，跳过。使用 --force 覆盖。")
            conn.close()
            return 0

    content   = build_content(kind, summary, details, pattern, area, correct)
    tags      = [t for t in [kind, pattern, area] if t]
    source_id = f"lesson:{kind}:{hashlib.sha256(summary.encode('utf-8')).hexdigest()[:8]}"
    ts        = now_ms()
    cid       = make_id(kind, source_id, 0, content)

    conn.execute("""
        INSERT INTO lessons_v2
        (id, lesson_type, summary, details, pattern, area, source_id, source_ref,
         owner, value_score, next_action, timestamp_ms, time_range_start_ms,
         time_range_end_ms, tags_json, content, token_count, seq_in_source,
         created_at_ms, lifecycle_status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        cid, kind, summary, details or '', pattern or '', area or '',
        source_id, None, 'reflection-compound', 0.0, next_action or '',
        ts, ts, ts,
        json.dumps(tags, ensure_ascii=False), content, max(1, len(content)//4),
        0, ts, 'admitted'
    ))
    conn.commit()
    conn.close()
    print(f"[log] ✅ 写入 {kind} → lessons_v2 (id={cid[:12]})")
    return 0


def cmd_promote(root: Path, lesson_id: str):
    conn = open_db(root)
    cur = conn.execute(
        "UPDATE lessons_v2 SET lifecycle_status='admitted', value_score=value_score+1.0 "
        "WHERE id=? AND lifecycle_status IN ('pending','admitted')",
        (lesson_id,))
    conn.commit()
    if cur.rowcount:
        print(f"[promote] ✅ {lesson_id[:12]} → admitted")
    else:
        print(f"[promote] ⚠️  未找到或状态不对")
    conn.close()


def cmd_archive(root: Path, lesson_id: str):
    conn = open_db(root)
    cur = conn.execute(
        "UPDATE lessons_v2 SET lifecycle_status='archived' WHERE id=?",
        (lesson_id,))
    conn.commit()
    print(f"[archive] ✅ {lesson_id[:12]}" if cur.rowcount else f"[archive] ⚠️  未找到")
    conn.close()


def cmd_stats(root: Path):
    conn = open_db(root)
    cur = conn.cursor()
    cur.execute("SELECT lesson_type, COUNT(*), AVG(value_score) FROM lessons_v2 "
                "WHERE lifecycle_status!='archived' GROUP BY lesson_type")
    print("=== 按类型统计 ===")
    for row in cur.fetchall():
        print(f"  {row[0]:12}  {row[1]:3} 条  avg_score={row[2]:.2f}")
    cur.execute("SELECT COUNT(*) FROM lessons_v2 WHERE lifecycle_status='pending'")
    print(f"  pending:    {cur.fetchone()[0]} 条")
    cur.execute("SELECT COUNT(*) FROM lessons_v2 WHERE lifecycle_status='archived'")
    print(f"  archived:   {cur.fetchone()[0]} 条")
    cur.execute("SELECT COUNT(*) FROM lessons_v2")
    print(f"  总计:       {cur.fetchone()[0]} 条")
    conn.close()


def cmd_upgrade_schema(root: Path):
    """从 legacy mem_tree_chunks 升级至 v2（已内置于 open_db，可安全重复执行）"""
    conn = open_db(root)
    conn.close()
    print("[upgrade] schema 已就绪（FTS5 + lessons_v2 + 触发器）")


# ── main ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="self-improving-compound learnings 引擎 v2（FTS5）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=None,
                        help="workspace 根目录（默认从 OPENCLAW_WORKSPACE 推导）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="检索教训（默认 FTS5）")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--type",  dest="lesson_type", default=None,
                          choices=['learning','correction','error','feature'])
    p_search.add_argument("--fts",   action="store_true",
                          help="强制使用 FTS5 全文检索（默认）")
    p_search.add_argument("--like",  action="store_true",
                          help="改用 LIKE 模糊检索")

    def add_log(name):
        p = sub.add_parser(name, help=f"写入 {name[4:]} 教训")
        p.add_argument("--summary",     required=True)
        p.add_argument("--details",    default=None)
        p.add_argument("--pattern",    default=None)
        p.add_argument("--area",       default=None)
        p.add_argument("--correct",    default=None)
        p.add_argument("--next-action",dest="next_action", default=None)
        p.add_argument("--force",      action="store_true")
        return p

    add_log("log-learning")
    add_log("log-correction")
    add_log("log-error")
    add_log("log-feature")

    p_promote  = sub.add_parser("promote",  help="晋升记录 pending→admitted")
    p_promote.add_argument("lesson_id")
    p_archive  = sub.add_parser("archive",  help="归档记录")
    p_archive.add_argument("lesson_id")
    p_stats    = sub.add_parser("stats",    help="统计信息")
    p_upgrade  = sub.add_parser("upgrade-schema", help="确认/升级 schema 至 v2")

    args = parser.parse_args(argv)

    if args.root:
        root = Path(args.root).expanduser().resolve()
    elif os.environ.get("OPENCLAW_WORKSPACE"):
        root = Path(os.environ["OPENCLAW_WORKSPACE"]).expanduser().resolve()
    else:
        root = Path.home() / ".workbuddy"
    if not root.exists():
        print(f"[error] root 不存在: {root}", file=sys.stderr)
        return 1

    use_fts = not getattr(args, 'like', False)

    if args.cmd == "search":
        return cmd_search(root, args.query, args.limit,
                          getattr(args, 'lesson_type', None), use_fts)
    elif args.cmd == "log-learning":
        return cmd_log(root,'learning', args.summary, args.details,
                       args.pattern, args.area, None, args.next_action, args.force)
    elif args.cmd == "log-correction":
        return cmd_log(root,'correction', args.summary, None,
                       args.pattern, args.area, args.correct, args.next_action, args.force)
    elif args.cmd == "log-error":
        return cmd_log(root,'error', args.summary, args.details,
                       args.pattern, args.area, None, args.next_action, args.force)
    elif args.cmd == "log-feature":
        return cmd_log(root,'feature', args.summary, args.details,
                       None, args.area, None, args.next_action, args.force)
    elif args.cmd == "promote":
        return cmd_promote(root, args.lesson_id) or 0
    elif args.cmd == "archive":
        return cmd_archive(root, args.lesson_id) or 0
    elif args.cmd == "stats":
        return cmd_stats(root) or 0
    elif args.cmd == "upgrade-schema":
        return cmd_upgrade_schema(root) or 0
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
