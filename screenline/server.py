"""REST API on http.server (stdlib only).

Endpoints:
  POST /screen                 {"name": "...", "threshold": 80 (optional)}
  GET  /cases                  ?status=open (optional filter)
  POST /cases/{id}/decision    {"decision": "in_review"|"cleared"|"escalated",
                                "reviewer": "...", "reason": "..."}
  GET  /audit                  ?case_id=N (optional filter)
  GET  /health
"""
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .service import ScreeningService
from .store import Store, InvalidTransition

_DECISION_PATH = re.compile(r"^/cases/(\d+)/decision$")


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep test/server output quiet
            pass

        def _send(self, status, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                return json.loads(raw.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return None

        def do_GET(self):
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/health":
                return self._send(200, {"status": "ok"})
            if parsed.path == "/cases":
                status = qs.get("status", [None])[0]
                return self._send(200, {"cases": service.store.list_cases(status=status)})
            if parsed.path == "/audit":
                case_id = qs.get("case_id", [None])[0]
                return self._send(
                    200,
                    {"audit": service.store.list_audit(case_id=int(case_id) if case_id else None)},
                )
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            if parsed.path == "/screen":
                data = self._read_json()
                if data is None or not data.get("name"):
                    return self._send(400, {"error": "JSON body with 'name' is required"})
                result = service.screen(data["name"], threshold=data.get("threshold"))
                return self._send(200, result)
            m = _DECISION_PATH.match(parsed.path)
            if m:
                data = self._read_json()
                if data is None or not data.get("decision"):
                    return self._send(400, {"error": "'decision' is required"})
                try:
                    case = service.store.decide_case(
                        int(m.group(1)), data["decision"],
                        data.get("reviewer", ""), data.get("reason", ""),
                    )
                except KeyError:
                    return self._send(404, {"error": "case not found"})
                except InvalidTransition as exc:
                    return self._send(409, {"error": str(exc)})
                except ValueError as exc:
                    return self._send(400, {"error": str(exc)})
                return self._send(200, case)
            return self._send(404, {"error": "not found"})

    return Handler


def create_server(host="127.0.0.1", port=8000, db_path=":memory:", threshold=80.0, load_sample=True):
    service = ScreeningService(Store(db_path), threshold=threshold)
    if load_sample:
        service.load_sample_watchlist()
    return ThreadingHTTPServer((host, port), make_handler(service)), service


def main():
    server, _ = create_server(port=8000, db_path="screenline.db")
    print("ScreenLine listening on http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
