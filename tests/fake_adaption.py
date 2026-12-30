"""A pretend Adaption API on 127.0.0.1, for tests. Records every request. Never talks to the real one.

Response shapes follow the types in the adaption 0.21.0 SDK. What the real server does with a
repeated launch that has no key is unknown, so this one starts a run for each copy.
"""
from __future__ import annotations

import io
import json
import socket
import struct
import sys
import tarfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

GOOD_KEY = "pt_test_fake"
SRC = "11111111-1111-4111-8111-111111111111"


class FakeAdaption:
    """with FakeAdaption(drop_launches=1) as api: ... api.url, api.launches"""

    def __init__(self, price: float = 12.0, balance: float = 100.0, drop_launches: int = 0,
                 train_price: Any = 30.0, run_status: str = "succeeded", win_rate: float = 0.72,
                 polls_until_done: int = 1, launch_status: int = 0, get_errors: int = 0, usable: int = 900):
        self.price, self.balance, self.drop = price, balance, drop_launches
        self.train_price, self.run_status, self.win_rate = train_price, run_status, win_rate
        self.polls_until_done, self.launch_status, self.get_errors = polls_until_done, launch_status, get_errors
        self.usable = usable
        self.requests: List[Dict[str, Any]] = []
        self.runs: Dict[str, str] = {}      # run or dataset id -> kind
        self.by_key: Dict[str, str] = {}
        self.polls: Dict[str, int] = {}
        self.uploaded = b""
        self.list_runs = False
        self.in_place = False               # True: an adaptation keeps the dataset's own ID
        self.extra_runs: List[Dict[str, Any]] = []  # runs started by somebody else
        self.why = "Training data had no usable rows"
        self.mcp_error = ""
        self.launch_body = b""
        self.rows = b'{"prompt":"a","completion":"b"}\n'
        self.evaluation = "succeeded"
        self.created = ""
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            info = tarfile.TarInfo("adapter.bin")
            info.size = 7
            tar.addfile(info, io.BytesIO(b"weights"))
        self.model = buffer.getvalue()
        self.lock = threading.Lock()

    @property
    def launches(self) -> List[Dict[str, Any]]:
        """Every request that would start paid work."""
        return [r for r in self.requests if r["paid"]]

    def __enter__(self) -> "FakeAdaption":
        api = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def reply(self, code: int, body: Any, kind: str = "application/json") -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def drop(self) -> None:
                # Work was accepted, then the line went dead: what a timeout looks like.
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0))
                self.close_connection = True
                self.connection.close()

            def handle_any(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with api.lock:
                    api.answer(self, self.command, self.path.split("?")[0], self.path, raw)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *a: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ------------------------------------------------------------------
    def answer(self, h: Any, method: str, path: str, full: str, raw: bytes) -> None:
        if path == "/s3":
            self.uploaded = raw
            self.requests.append({"method": method, "path": path, "body": None, "paid": False})
            return h.reply(200, b"")
        body = json.loads(raw) if raw[:1] in (b"{", b"[") else {}
        tail = path.removeprefix("/api/v1/")
        parts = tail.split("/")
        args = body.get("params", {}).get("arguments", {}) if tail == "mcp" else body
        paid = method == "POST" and not args.get("estimate") and (
            (parts[0] == "datasets" and parts[-1] in ("adapt", "run"))
            or tail == "autoscientist"
            or (tail == "mcp" and body.get("params", {}).get("name") == "create_autoscientist_run"))
        key = args.get("idempotency_key") or (args.get("job_specification") or {}).get("idempotency_key")
        self.requests.append({"method": method, "path": path, "query": full, "body": body, "paid": paid, "key": key})
        if h.headers.get("Authorization") != "Bearer " + GOOD_KEY:
            return h.reply(401, {"message": "Invalid API key", "statusCode": 401})
        if method == "GET" and self.get_errors:
            self.get_errors -= 1
            return h.reply(503, {"message": "busy"})
        if paid:
            return self.launch(h, tail, body, key)
        if tail == "mcp":
            return self.mcp(h, body)
        if parts[0] == "datasets":
            return self.dataset(h, method, parts, body)
        return self.training(h, method, parts)

    def launch(self, h: Any, tail: str, body: Dict[str, Any], key: Any) -> None:
        if self.launch_status:
            return h.reply(self.launch_status, {"message": "launch refused by the fake server"})
        rid = self.by_key.get(key) if key else None
        if rid is None:
            rid = tail.split("/")[1] if self.in_place and tail != "autoscientist" else str(uuid.uuid4())
            self.runs[rid] = "training" if tail == "autoscientist" else "dataset"
            if key:
                self.by_key[key] = rid
        if self.drop > 0:
            self.drop -= 1
            return h.drop()
        if self.launch_body:
            return h.reply(200, self.launch_body)
        if tail == "autoscientist":
            return h.reply(201, self.run(rid, "pending"))
        h.reply(200, {"run_id": str(uuid.uuid4()), "dataset_id": rid, "estimate": False, "estimatedMinutes": 3,
                      "estimatedCreditsConsumed": self.price, "multimodalPricingApplied": False})

    def mcp(self, h: Any, body: Dict[str, Any]) -> None:
        out = {"estimate": True, "estimated_credits": self.train_price, "available_credits": self.balance,
               "can_afford": True, "usable_rows": self.usable, "total_rows": 1000}
        if self.mcp_error:
            return h.reply(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": self.mcp_error}})
        h.reply(200, {"jsonrpc": "2.0", "id": body.get("id"),
                      "result": {"content": [{"type": "text", "text": json.dumps(out)}]}})

    def state(self, rid: str) -> str:
        n = self.polls[rid] = self.polls.get(rid, 0) + 1
        return self.run_status if n > self.polls_until_done else "running"

    def dataset(self, h: Any, method: str, parts: List[str], body: Dict[str, Any]) -> None:
        if len(parts) == 1 and method == "POST":
            return h.reply(201, {"dataset_id": SRC, "status": "pending", "upload_instructions": {
                "url": self.url + "/s3?X-Amz-Signature=secretsignature", "method": "PUT", "s3_key": "k"}})
        if len(parts) == 1:
            return h.reply(200, {"datasets": [], "next_cursor": None})
        rid, last = parts[1], parts[-1]
        if last == "complete":
            return h.reply(200, {"dataset_id": rid, "status": "pending"})
        if last in ("adapt", "run"):
            return h.reply(200, {"run_id": None, "dataset_id": None, "estimate": True, "estimatedMinutes": 3,
                                 "estimatedCreditsConsumed": self.price, "multimodalPricingApplied": False})
        if last == "status":
            s = "awaiting_input" if rid not in self.runs else self.state(rid)
            err = {"message": "Column mapping matched no rows", "code": "E0100"} if s == "failed" else None
            return h.reply(200, {"dataset_id": rid, "status": s, "row_count": 1000, "error_data": err,
                                 "progress": {"percent": 40} if s == "running" else None})
        if last == "evaluation" and self.evaluation != "succeeded":
            return h.reply(200, {"dataset_id": rid, "status": self.evaluation, "raw_results": None, "quality": None})
        if last == "evaluation":
            return h.reply(200, {"dataset_id": rid, "status": "succeeded", "raw_results": None, "quality": {
                "grade_before": "C", "grade_after": "B", "score_before": 6.0, "score_after": 7.5,
                "percentile_after": 70, "improvement_percent": 25.0}})
        if last == "download":
            return h.reply(200, self.rows, "application/octet-stream")
        h.reply(404, {"message": "Dataset not found"})

    def run(self, rid: str, status: str) -> Dict[str, Any]:
        done = status == "succeeded"
        return {"id": rid, "dataset_id": SRC, "model": "Qwen/Qwen3.5-4B", "status": status,
                "created_at": "2026-12-30T10:00:00Z", "completed_at": "2026-12-30T12:00:00Z" if done else None,
                "iterations_completed": 1 if done else 0, "max_iterations": 1, "target_win_rate": 0.6,
                "best_win_rate": self.win_rate if done else None, "training_method": "instruction",
                "download_available": done, "error": self.why if status == "failed" else None}

    def training(self, h: Any, method: str, parts: List[str]) -> None:
        if len(parts) < 2:
            from datetime import datetime, timezone
            now = datetime.now(timezone.utc).isoformat()
            found = [dict(self.run(r, "running"), created_at=self.created or now) for r, k in self.runs.items() if k == "training"]
            return h.reply(200, {"runs": (found if self.list_runs else []) + self.extra_runs, "next_cursor": None})
        if parts[1] == "models":
            return h.reply(200, {"models": [{"id": "Qwen/Qwen3.5-4B", "display_name": "Qwen 4B", "methods": ["sft", "dpo"],
                                             "training_types": ["lora"], "train_with_reasoning": True}]})
        if parts[-1] == "download":
            return h.reply(200, self.model, "application/octet-stream")
        if self.runs.get(parts[1]) != "training":
            return h.reply(404, {"message": "Run not found"})
        h.reply(200, self.run(parts[1], self.state(parts[1])))
