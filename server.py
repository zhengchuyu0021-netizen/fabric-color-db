import argparse
import json
import re
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import db

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML = BASE_DIR / "index.html"


def parse_bulk_lines(text: str) -> list[dict]:
    """
    Parse pasted lines into mapping items.
    Supported line formats (tab / comma / Chinese comma / spaces / arrow):
      自家色号  供应商色号  [颜色名称]  [备注]
    Example:
      1, 15, 奶白
      2 -> 8 藏青
      03\t22\t浅灰\t热卖
    """
    items = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Skip obvious header row
        if any(h in line for h in ("自家色号", "供应商色号")) and ("色号" in line):
            continue
        # Normalize separators
        cleaned = re.sub(r"\s*(?:->|→|↔|<->|=|：|:)\s*", "\t", line)
        if "\t" in cleaned:
            parts = [p.strip() for p in cleaned.split("\t") if p.strip()]
        elif re.search(r"[,，]", cleaned):
            parts = [p.strip() for p in re.split(r"[,，]", cleaned)]
        else:
            parts = [p.strip() for p in re.split(r"\s+", cleaned) if p.strip()]

        if len(parts) >= 2:
            items.append(
                {
                    "my_code": parts[0],
                    "supplier_code": parts[1],
                    "color_name": parts[2] if len(parts) >= 3 else "",
                    "notes": parts[3] if len(parts) >= 4 else "",
                }
            )
    return items


class ColorDBHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        # Keep console output concise
        pass

    def _send_json(self, data, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json({"error": message}, status=status)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                html = INDEX_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if path == "/api/stats":
                self._send_json(db.get_stats())
                return

            if path == "/api/cards":
                supplier = qs.get("supplier", [None])[0]
                self._send_json({"cards": db.list_cards(supplier=supplier)})
                return

            if path == "/api/mappings":
                q = qs.get("q", [""])[0]
                card_id_raw = qs.get("card_id", [None])[0]
                card_id = int(card_id_raw) if card_id_raw else None
                supplier = qs.get("supplier", [None])[0] or None
                mode = qs.get("mode", ["all"])[0]
                exact = qs.get("exact", ["0"])[0] in ("1", "true", "True")
                rows = db.search_mappings(
                    query=q, card_id=card_id, supplier=supplier, mode=mode, exact=exact
                )
                self._send_json({"mappings": rows})
                return

            if path == "/api/export":
                card_id_raw = qs.get("card_id", [None])[0]
                card_id = int(card_id_raw) if card_id_raw else None
                csv_data = db.export_csv(card_id=card_id).encode("utf-8")
                filename = f"fabric_colors_{card_id}.csv" if card_id else "fabric_colors_all.csv"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.send_header("Content-Length", str(len(csv_data)))
                self.end_headers()
                self.wfile.write(csv_data)
                return

            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/cards":
                card = db.upsert_card(
                    supplier=body.get("supplier", ""),
                    fabric_name=body.get("fabric_name", ""),
                    supplier_card_name=body.get("supplier_card_name", ""),
                    notes=body.get("notes", ""),
                    card_id=body.get("id"),
                )
                self._send_json({"card": card})
                return

            if path == "/api/mappings":
                mapping = db.upsert_mapping(
                    card_id=int(body["card_id"]),
                    my_code=body.get("my_code", ""),
                    supplier_code=body.get("supplier_code", ""),
                    color_name=body.get("color_name", ""),
                    sort_order=body.get("sort_order"),
                    notes=body.get("notes", ""),
                    mapping_id=body.get("id"),
                )
                self._send_json({"mapping": mapping})
                return

            if path == "/api/mappings/batch":
                card_id = int(body["card_id"])
                items = body.get("items")
                if items is None and "text" in body:
                    items = parse_bulk_lines(body["text"])
                if not items:
                    self._send_error_json("没有识别到有效的色号对照行（每行需包含：自家色号 供应商色号）")
                    return
                result = db.batch_upsert_mappings(card_id=card_id, items=items)
                self._send_json({"result": result})
                return

            if path == "/api/convert":
                card_id = int(body["card_id"])
                direction = body.get("direction", "my_to_supplier")
                text = body.get("text", "")
                res = db.batch_convert(card_id=card_id, text=text, direction=direction)
                self._send_json(res)
                return

            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            m_card = re.match(r"^/api/cards/(\d+)$", path)
            if m_card:
                ok = db.delete_card(int(m_card.group(1)))
                self._send_json({"deleted": ok})
                return

            m_map = re.match(r"^/api/mappings/(\d+)$", path)
            if m_map:
                ok = db.delete_mapping(int(m_map.group(1)))
                self._send_json({"deleted": ok})
                return

            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    db.init_db()
    server = ThreadingHTTPServer((host, port), ColorDBHandler)
    url = f"http://{host}:{port}"
    print(f"布料色卡色号对照库已启动: {url}")
    print("按 Ctrl+C 停止服务。")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="布料色卡色号对照库 Web 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, open_browser=args.open)
