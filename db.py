import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "fabric_colors.db"


@contextmanager
def get_conn(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS color_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                supplier TEXT NOT NULL,
                fabric_name TEXT NOT NULL,
                supplier_card_name TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                UNIQUE(supplier, fabric_name)
            );

            CREATE TABLE IF NOT EXISTS color_mappings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id INTEGER NOT NULL,
                my_code TEXT NOT NULL,
                supplier_code TEXT NOT NULL,
                color_name TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (card_id) REFERENCES color_cards(id) ON DELETE CASCADE,
                UNIQUE(card_id, my_code)
            );

            CREATE INDEX IF NOT EXISTS idx_mappings_card ON color_mappings(card_id);
            CREATE INDEX IF NOT EXISTS idx_mappings_my_code ON color_mappings(my_code);
            CREATE INDEX IF NOT EXISTS idx_mappings_supplier_code ON color_mappings(supplier_code);
            CREATE INDEX IF NOT EXISTS idx_mappings_color_name ON color_mappings(color_name);
            """
        )


def natural_sort_key(text: str) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(text or ""))]


def normalize_code(code: Any) -> str:
    return str(code or "").strip()


def upsert_card(
    supplier: str,
    fabric_name: str,
    supplier_card_name: str = "",
    notes: str = "",
    card_id: Optional[int] = None,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    supplier = supplier.strip()
    fabric_name = fabric_name.strip()
    supplier_card_name = (supplier_card_name or "").strip()
    notes = (notes or "").strip()
    if not supplier or not fabric_name:
        raise ValueError("供应商和布料/色卡型号不能为空")

    with get_conn(db_path) as conn:
        if card_id:
            conn.execute(
                """
                UPDATE color_cards
                SET supplier = ?, fabric_name = ?, supplier_card_name = ?, notes = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (supplier, fabric_name, supplier_card_name, notes, card_id),
            )
            row = conn.execute("SELECT * FROM color_cards WHERE id = ?", (card_id,)).fetchone()
            if not row:
                raise ValueError(f"未找到 ID={card_id} 的色卡")
            return dict(row)

        existing = conn.execute(
            "SELECT id FROM color_cards WHERE supplier = ? AND fabric_name = ?",
            (supplier, fabric_name),
        ).fetchone()
        if existing:
            cid = existing["id"]
            conn.execute(
                """
                UPDATE color_cards
                SET supplier_card_name = CASE WHEN ? != '' THEN ? ELSE supplier_card_name END,
                    notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                    updated_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (supplier_card_name, supplier_card_name, notes, notes, cid),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO color_cards (supplier, fabric_name, supplier_card_name, notes)
                VALUES (?, ?, ?, ?)
                """,
                (supplier, fabric_name, supplier_card_name, notes),
            )
            cid = cur.lastrowid

        row = conn.execute("SELECT * FROM color_cards WHERE id = ?", (cid,)).fetchone()
        return dict(row)


def list_cards(supplier: Optional[str] = None, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    sql = """
        SELECT c.*, COUNT(m.id) AS color_count
        FROM color_cards c
        LEFT JOIN color_mappings m ON m.card_id = c.id
    """
    params: List[Any] = []
    if supplier:
        sql += " WHERE c.supplier = ?"
        params.append(supplier.strip())
    sql += " GROUP BY c.id ORDER BY c.supplier ASC, c.fabric_name ASC"

    with get_conn(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def delete_card(card_id: int, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM color_cards WHERE id = ?", (card_id,))
        return cur.rowcount > 0


def upsert_mapping(
    card_id: int,
    my_code: str,
    supplier_code: str,
    color_name: str = "",
    sort_order: Optional[int] = None,
    notes: str = "",
    mapping_id: Optional[int] = None,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    my_code = normalize_code(my_code)
    supplier_code = normalize_code(supplier_code)
    color_name = (color_name or "").strip()
    notes = (notes or "").strip()
    if not my_code or not supplier_code:
        raise ValueError("自家色号和供应商色号不能为空")

    with get_conn(db_path) as conn:
        if sort_order is None:
            m = re.search(r"\d+", my_code)
            sort_order = int(m.group()) if m else 0

        if mapping_id:
            conn.execute(
                """
                UPDATE color_mappings
                SET my_code = ?, supplier_code = ?, color_name = ?, sort_order = ?, notes = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE id = ? AND card_id = ?
                """,
                (my_code, supplier_code, color_name, sort_order, notes, mapping_id, card_id),
            )
            row = conn.execute("SELECT * FROM color_mappings WHERE id = ?", (mapping_id,)).fetchone()
            if not row:
                raise ValueError(f"未找到 ID={mapping_id} 的色号记录")
            return dict(row)

        conn.execute(
            """
            INSERT INTO color_mappings (card_id, my_code, supplier_code, color_name, sort_order, notes)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(card_id, my_code) DO UPDATE SET
                supplier_code = excluded.supplier_code,
                color_name = CASE WHEN excluded.color_name != '' THEN excluded.color_name ELSE color_mappings.color_name END,
                sort_order = excluded.sort_order,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE color_mappings.notes END,
                updated_at = datetime('now', 'localtime')
            """,
            (card_id, my_code, supplier_code, color_name, sort_order, notes),
        )
        row = conn.execute(
            "SELECT * FROM color_mappings WHERE card_id = ? AND my_code = ?",
            (card_id, my_code),
        ).fetchone()
        return dict(row)


def batch_upsert_mappings(
    card_id: int,
    items: List[Dict[str, Any]],
    db_path: Path = DB_PATH,
) -> Dict[str, int]:
    inserted_or_updated = 0
    skipped = 0
    with get_conn(db_path) as conn:
        card = conn.execute("SELECT id FROM color_cards WHERE id = ?", (card_id,)).fetchone()
        if not card:
            raise ValueError(f"色卡 ID={card_id} 不存在")

        for idx, item in enumerate(items, start=1):
            my_code = normalize_code(item.get("my_code"))
            supplier_code = normalize_code(item.get("supplier_code"))
            color_name = str(item.get("color_name") or "").strip()
            notes = str(item.get("notes") or "").strip()
            if not my_code or not supplier_code:
                skipped += 1
                continue

            sort_order = item.get("sort_order")
            if sort_order is None or sort_order == "":
                m = re.search(r"\d+", my_code)
                sort_order = int(m.group()) if m else idx
            else:
                sort_order = int(sort_order)

            conn.execute(
                """
                INSERT INTO color_mappings (card_id, my_code, supplier_code, color_name, sort_order, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id, my_code) DO UPDATE SET
                    supplier_code = excluded.supplier_code,
                    color_name = CASE WHEN excluded.color_name != '' THEN excluded.color_name ELSE color_mappings.color_name END,
                    sort_order = excluded.sort_order,
                    notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE color_mappings.notes END,
                    updated_at = datetime('now', 'localtime')
                """,
                (card_id, my_code, supplier_code, color_name, sort_order, notes),
            )
            inserted_or_updated += 1

    return {"saved": inserted_or_updated, "skipped": skipped}


def delete_mapping(mapping_id: int, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM color_mappings WHERE id = ?", (mapping_id,))
        return cur.rowcount > 0


def search_mappings(
    query: str = "",
    card_id: Optional[int] = None,
    supplier: Optional[str] = None,
    mode: str = "all",
    exact: bool = False,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    sql = """
        SELECT
            m.id, m.card_id, m.my_code, m.supplier_code, m.color_name, m.sort_order, m.notes,
            m.updated_at, c.supplier, c.fabric_name, c.supplier_card_name
        FROM color_mappings m
        JOIN color_cards c ON c.id = m.card_id
        WHERE 1=1
    """
    params: List[Any] = []

    if card_id:
        sql += " AND m.card_id = ?"
        params.append(int(card_id))
    if supplier:
        sql += " AND c.supplier = ?"
        params.append(supplier.strip())

    q = (query or "").strip()
    if q:
        if exact:
            if mode == "my":
                sql += " AND LOWER(m.my_code) = LOWER(?)"
                params.append(q)
            elif mode == "supplier":
                sql += " AND LOWER(m.supplier_code) = LOWER(?)"
                params.append(q)
            else:
                sql += " AND (LOWER(m.my_code) = LOWER(?) OR LOWER(m.supplier_code) = LOWER(?))"
                params.extend([q, q])
        else:
            like = f"%{q}%"
            if mode == "my":
                sql += " AND m.my_code LIKE ?"
                params.append(like)
            elif mode == "supplier":
                sql += " AND m.supplier_code LIKE ?"
                params.append(like)
            else:
                sql += """
                    AND (
                        m.my_code LIKE ?
                        OR m.supplier_code LIKE ?
                        OR m.color_name LIKE ?
                        OR m.notes LIKE ?
                        OR c.supplier LIKE ?
                        OR c.fabric_name LIKE ?
                        OR c.supplier_card_name LIKE ?
                    )
                """
                params.extend([like] * 7)

    with get_conn(db_path) as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    # Sort exact matches first when searching, then by card and natural my_code order
    ql = q.lower()
    rows.sort(
        key=lambda r: (
            0 if ql and (r["my_code"].lower() == ql or r["supplier_code"].lower() == ql) else 1,
            r["supplier"],
            r["fabric_name"],
            r["sort_order"],
            natural_sort_key(r["my_code"]),
        )
    )
    return rows


def _strip_code_variants(code: str) -> List[str]:
    """Generate lookup variants (e.g. '01' <-> '1', '#12' <-> '12', '12号' <-> '12')."""
    raw = code.strip()
    variants = [raw.lower()]
    cleaned = re.sub(r"^[#＃NoNO\.]+", "", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"[号色]+$", "", cleaned).strip()
    if cleaned and cleaned.lower() not in variants:
        variants.append(cleaned.lower())
    if cleaned.isdigit():
        no_zero = str(int(cleaned))
        if no_zero not in variants:
            variants.append(no_zero)
    return variants


def parse_batch_convert_input(text: str) -> List[Tuple[str, str]]:
    """
    Parse user input for batch conversion.
    Supports:
      - Comma / Chinese comma / semicolon separated codes on one line: "1, 5, 12, 28"
      - One item per line, optionally with trailing quantity/note: "12 50米" or "12号  3匹"
    Returns list of (code, extra_note).
    """
    results: List[Tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # If the line contains commas/semicolons/Chinese commas, split into multiple codes
        if re.search(r"[,，、;；]", line):
            for part in re.split(r"[,，、;；]+", line):
                part = part.strip()
                if part:
                    tokens = re.split(r"\s+", part, maxsplit=1)
                    results.append((tokens[0], tokens[1] if len(tokens) > 1 else ""))
        else:
            tokens = re.split(r"[\s\t:：]+", line, maxsplit=1)
            code = tokens[0].strip()
            extra = tokens[1].strip() if len(tokens) > 1 else ""
            # If the second part looks like another plain code list (all short tokens without units like 米/匹/码/kg),
            # e.g. "1 5 12 28" on a single line, split all of them as separate codes.
            all_parts = line.split()
            if len(all_parts) > 2 and all(re.match(r"^[#＃]?[A-Za-z0-9\-]+号?$", p) for p in all_parts):
                for p in all_parts:
                    results.append((p, ""))
            elif code:
                results.append((code, extra))
    return results


def batch_convert(
    card_id: int,
    text: str,
    direction: str = "my_to_supplier",
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    with get_conn(db_path) as conn:
        card_row = conn.execute("SELECT * FROM color_cards WHERE id = ?", (card_id,)).fetchone()
        if not card_row:
            raise ValueError(f"色卡 ID={card_id} 不存在")
        mappings = [dict(r) for r in conn.execute("SELECT * FROM color_mappings WHERE card_id = ?", (card_id,)).fetchall()]

    # Build lookup index
    exact_map: Dict[str, List[Dict[str, Any]]] = {}
    variant_map: Dict[str, List[Dict[str, Any]]] = {}

    src_field = "my_code" if direction == "my_to_supplier" else "supplier_code"
    dst_field = "supplier_code" if direction == "my_to_supplier" else "my_code"

    for m in mappings:
        key = m[src_field].strip().lower()
        exact_map.setdefault(key, []).append(m)
        for v in _strip_code_variants(m[src_field]):
            variant_map.setdefault(v, []).append(m)

    parsed = parse_batch_convert_input(text)
    items = []
    matched_count = 0
    unmatched_count = 0

    for input_code, extra in parsed:
        matches = exact_map.get(input_code.strip().lower())
        if not matches:
            for v in _strip_code_variants(input_code):
                if v in variant_map:
                    matches = variant_map[v]
                    break

        if matches:
            matched_count += 1
            items.append(
                {
                    "input": input_code,
                    "extra": extra,
                    "found": True,
                    "targets": [
                        {
                            "code": m[dst_field],
                            "my_code": m["my_code"],
                            "supplier_code": m["supplier_code"],
                            "color_name": m["color_name"],
                            "notes": m["notes"],
                        }
                        for m in matches
                    ],
                }
            )
        else:
            unmatched_count += 1
            items.append(
                {
                    "input": input_code,
                    "extra": extra,
                    "found": False,
                    "targets": [],
                }
            )

    return {
        "card": dict(card_row),
        "direction": direction,
        "total": len(parsed),
        "matched": matched_count,
        "unmatched": unmatched_count,
        "items": items,
    }


def export_csv(card_id: Optional[int] = None, db_path: Path = DB_PATH) -> str:
    rows = search_mappings(card_id=card_id, db_path=db_path)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["供应商", "布料/色卡型号", "供应商色卡名", "自家色号", "供应商色号", "颜色名称", "备注"])
    for r in rows:
        writer.writerow(
            [
                r["supplier"],
                r["fabric_name"],
                r["supplier_card_name"],
                r["my_code"],
                r["supplier_code"],
                r["color_name"],
                r["notes"],
            ]
        )
    return "\ufeff" + output.getvalue()


def get_stats(db_path: Path = DB_PATH) -> Dict[str, int]:
    with get_conn(db_path) as conn:
        suppliers = conn.execute("SELECT COUNT(DISTINCT supplier) FROM color_cards").fetchone()[0]
        cards = conn.execute("SELECT COUNT(*) FROM color_cards").fetchone()[0]
        mappings = conn.execute("SELECT COUNT(*) FROM color_mappings").fetchone()[0]
    return {"suppliers": suppliers, "cards": cards, "mappings": mappings}


def main() -> None:
    init_db()
    parser = argparse.ArgumentParser(description="布料色卡色号对照库 CLI")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("init", help="初始化数据库")
    sub.add_parser("cards", help="列出所有色卡")

    p_q = sub.add_parser("query", help="查询色号")
    p_q.add_argument("keyword", nargs="?", default="", help="搜索关键词")
    p_q.add_argument("--card", type=int, default=None, help="色卡 ID")
    p_q.add_argument("--supplier", default=None, help="供应商名称")
    p_q.add_argument("--mode", choices=["all", "my", "supplier"], default="all")

    p_c = sub.add_parser("convert", help="批量转换色号")
    p_c.add_argument("--card", type=int, required=True, help="色卡 ID")
    p_c.add_argument("--dir", choices=["my_to_supplier", "supplier_to_my"], default="my_to_supplier")
    p_c.add_argument("text", help="要转换的色号列表")

    p_imp = sub.add_parser("import-json", help="从 JSON 文件导入色卡及色号")
    p_imp.add_argument("file", help="JSON 文件路径")

    args = parser.parse_args()
    if args.cmd == "init":
        print(f"数据库已初始化: {DB_PATH}")
    elif args.cmd == "cards":
        print(json.dumps(list_cards(), ensure_ascii=False, indent=2))
    elif args.cmd == "query":
        res = search_mappings(query=args.keyword, card_id=args.card, supplier=args.supplier, mode=args.mode)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "convert":
        res = batch_convert(card_id=args.card, text=args.text, direction=args.dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "import-json":
        data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        card = upsert_card(
            supplier=data["supplier"],
            fabric_name=data["fabric_name"],
            supplier_card_name=data.get("supplier_card_name", ""),
            notes=data.get("notes", ""),
        )
        res = batch_upsert_mappings(card["id"], data.get("mappings", []))
        print(json.dumps({"card": card, "result": res}, ensure_ascii=False, indent=2))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
