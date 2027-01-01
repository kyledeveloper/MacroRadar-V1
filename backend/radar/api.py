"""Read-only HTTP API with optional static dashboard hosting."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .application import dashboard
from . import monitor
from .data.history import KEYS, read_history


def response(path, root, now, mode, query=""):
    if path == "/health":
        return 200, b'{"status":"ok"}'
    if path == "/api/v1/history":
        params = parse_qs(query, keep_blank_values=True)
        metrics, periods = params.get("metric", []), params.get("days", ["30"])
        if len(metrics) != 1 or metrics[0] not in KEYS or len(periods) != 1 or periods[0] not in {"30", "90", "365"}:
            return 400, b'{"error":"invalid_history_query"}'
        try:
            result = read_history(root, now, metrics[0], int(periods[0]), demo=mode == "demo")
            return 200, json.dumps(result, allow_nan=False).encode()
        except (sqlite3.Error, ValueError, OSError):
            logging.exception("Cannot read metric history")
            return 503, b'{"error":"history_unavailable"}'
    if path == "/health/collector":
        result = monitor.collector_health(root, now, mode)
        return (503 if result["status"] == "degraded" else 200), json.dumps(result).encode()
    if path not in ("/api/v1/macro", "/health/data"):
        return 404, b'{"error":"not_found"}'
    try:
        report = dashboard(root, now, mode)
        health = monitor.data_health(root, now, report)
        if path == "/health/data":
            return (503 if health["status"] == "degraded" else 200), json.dumps(health).encode()
        report["health"] = health
        return 200, json.dumps(report, allow_nan=False).encode()
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        logging.exception("Cannot read published snapshot")
        return 503, b'{"error":"snapshot_unavailable"}'


def serve(root, mode, host, port, static=None):
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            target = urlsplit(self.path)
            path = target.path
            kind = "application/json"
            if static and (path == "/" or path.startswith("/assets/") or path == "/favicon.svg"):
                asset = (static / ("index.html" if path == "/" else path[1:])).resolve()
                if not asset.is_relative_to(static) or not asset.is_file():
                    self.send_error(404)
                    return
                status, body = 200, asset.read_bytes()
                kind = mimetypes.guess_type(asset)[0] or "application/octet-stream"
            else:
                status, body = response(path, root, datetime.now(timezone.utc), mode, target.query)
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if os.getenv("RADAR_ALLOWED_ORIGIN"):
                self.send_header("Access-Control-Allow-Origin", os.environ["RADAR_ALLOWED_ORIGIN"])
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

    with ThreadingHTTPServer((host, port), Handler) as server:
        logging.info("MacroRadar [%s] http://%s:%d", mode, host, server.server_port)
        server.serve_forever()

