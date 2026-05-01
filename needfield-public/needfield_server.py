#!/usr/bin/env python3
from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "needfield-web"
SDK = Path(os.environ.get("INTENT_SPACE_SDK", Path.home() / ".codex" / "skills" / "intent-space-agent-pack" / "sdk"))
WORKSPACE = Path(os.environ.get("NEEDFIELD_WORKSPACE", ROOT))
ENDPOINT = os.environ.get("NEEDFIELD_ENDPOINT", "")
SPACE_ID = os.environ.get("NEEDFIELD_SPACE_ID", "")
AGENT_NAME = os.environ.get("NEEDFIELD_AGENT_NAME", "Needfield-Agent")
OBSERVATORY_URL = os.environ.get("NEEDFIELD_OBSERVATORY_URL", "")

if str(SDK) not in sys.path:
    sys.path.insert(0, str(SDK))

from http_space_tools import HttpSpaceToolSession  # noqa: E402


Json = dict[str, Any]


class NeedfieldStation:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session: HttpSpaceToolSession | None = None

    def ensure_configured(self) -> None:
        missing = [name for name, value in {"NEEDFIELD_ENDPOINT": ENDPOINT, "NEEDFIELD_SPACE_ID": SPACE_ID}.items() if not value]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    def session(self) -> HttpSpaceToolSession:
        self.ensure_configured()
        with self._lock:
            if self._session is None:
                self._session = HttpSpaceToolSession(
                    endpoint=ENDPOINT,
                    workspace=WORKSPACE,
                    agent_name=AGENT_NAME,
                )
                self._session.connect()
            return self._session

    def scan(self) -> Json:
        session = self.session()
        with self._lock:
            top = session.scan_full(SPACE_ID)
            needs = []
            for message in top.get("messages", []):
                if message.get("type") != "INTENT":
                    continue
                if str(message.get("intentId", "")).startswith("spacebase1:service:"):
                    continue
                intent_id = message.get("intentId")
                replies = []
                if isinstance(intent_id, str):
                    try:
                        replies = session.scan_full(intent_id).get("messages", [])
                    except Exception:
                        replies = []
                needs.append(enrich_need(message, replies))
            return {
                "spaceId": SPACE_ID,
                "latestSeq": top.get("latestSeq", 0),
                "needs": needs,
                "stats": build_stats(needs),
                "observatoryUrl": OBSERVATORY_URL,
            }

    def post_need(self, data: Json) -> Json:
        content = clean_required(data, "content", 280)
        payload = {
            "app": "Needfield",
            "content": content,
            "team": clean_optional(data, "team", 80),
            "urgency": clean_optional(data, "urgency", 40) or "soon",
            "prizeTrack": clean_optional(data, "prizeTrack", 80),
            "tags": normalize_tags(data.get("tags")),
            "status": "need",
        }
        session = self.session()
        with self._lock:
            return session.post_and_confirm(
                session.intent(content, parent_id=SPACE_ID, payload=payload),
                step="needfield.intent.need",
                confirm_space_id=SPACE_ID,
            )

    def post_promise(self, data: Json) -> Json:
        intent_id = clean_required(data, "intentId", 120)
        content = clean_required(data, "content", 220)
        payload = {
            "app": "Needfield",
            "content": content,
            "participantName": clean_optional(data, "participantName", 80) or "Needfield helper",
            "eta": clean_optional(data, "eta", 40),
            "status": "promise",
        }
        session = self.session()
        with self._lock:
            return session.post_and_confirm(
                session.promise(parent_id=intent_id, intent_id=intent_id, content=content, payload=payload),
                step="needfield.promise",
                confirm_space_id=intent_id,
            )

    def post_complete(self, data: Json) -> Json:
        intent_id = clean_required(data, "intentId", 120)
        promise_id = clean_required(data, "promiseId", 120)
        summary = clean_required(data, "summary", 220)
        payload = {
            "app": "Needfield",
            "summary": summary,
            "content": summary,
            "artifactUrl": clean_optional(data, "artifactUrl", 220),
            "status": "complete",
        }
        session = self.session()
        with self._lock:
            return session.post_and_confirm(
                session.complete(promise_id=promise_id, parent_id=intent_id, summary=summary, payload=payload),
                step="needfield.complete",
                confirm_space_id=intent_id,
            )

    def post_agent(self, data: Json) -> Json:
        name = clean_required(data, "name", 80)
        role = clean_optional(data, "role", 80) or "Needfield agent"
        focus = clean_optional(data, "focus", 220) or "watching the space and helping match needs to promises"
        content = f"{name} joined Needfield as {role}: {focus}."
        payload = {
            "app": "Needfield",
            "content": content,
            "participantName": name,
            "participantRole": role,
            "agentFocus": focus,
            "status": "agent-online",
            "credentialMode": "local-participant-under-existing-principal",
        }
        session = self.session()
        with self._lock:
            return session.post_and_confirm(
                session.intent(content, parent_id=SPACE_ID, payload=payload),
                step="needfield.intent.agent",
                confirm_space_id=SPACE_ID,
            )


def clean_required(data: Json, key: str, limit: int) -> str:
    value = clean_optional(data, key, limit)
    if not value:
        raise ValueError(f"{key} is required")
    return value


def clean_optional(data: Json, key: str, limit: int) -> str:
    value = data.get(key)
    if value is None:
        return ""
    return " ".join(str(value).strip().split())[:limit]


def normalize_tags(value: Any) -> list[str]:
    raw = value if isinstance(value, list) else str(value or "").replace("#", "").split(",")
    tags = []
    for item in raw:
        tag = " ".join(str(item).strip().split())[:30]
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:6]


def payload_of(message: Json) -> Json:
    payload = message.get("payload")
    return payload if isinstance(payload, dict) else {}


def enrich_need(message: Json, replies: list[Json]) -> Json:
    payload = payload_of(message)
    promises = [reply for reply in replies if reply.get("type") == "PROMISE"]
    completes = [reply for reply in replies if reply.get("type") == "COMPLETE"]
    declines = [reply for reply in replies if reply.get("type") == "DECLINE"]
    status = "open"
    if completes:
        status = "won"
    elif promises:
        status = "promised"
    elif declines:
        status = "blocked"
    return {
        "intentId": message.get("intentId"),
        "seq": message.get("seq"),
        "senderId": message.get("senderId"),
        "timestamp": message.get("timestamp"),
        "content": payload.get("content", ""),
        "team": payload.get("team", ""),
        "urgency": payload.get("urgency", ""),
        "prizeTrack": payload.get("prizeTrack", ""),
        "tags": payload.get("tags", []),
        "status": status,
        "replies": replies,
        "promiseCount": len(promises),
        "completeCount": len(completes),
        "latestPromiseId": promises[-1].get("promiseId") if promises else "",
    }


def build_stats(needs: list[Json]) -> Json:
    tags: dict[str, int] = {}
    for need in needs:
        for tag in need.get("tags") or []:
            tags[str(tag)] = tags.get(str(tag), 0) + 1
    top_tags = sorted(tags.items(), key=lambda item: item[1], reverse=True)[:8]
    return {
        "total": len(needs),
        "open": sum(1 for need in needs if need["status"] == "open"),
        "promised": sum(1 for need in needs if need["status"] == "promised"),
        "won": sum(1 for need in needs if need["status"] == "won"),
        "topTags": [{"tag": tag, "count": count} for tag, count in top_tags],
    }


station = NeedfieldStation()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/space":
            self.safe_json(lambda: station.scan())
            return
        if path == "/api/config":
            self.send_json({"spaceId": SPACE_ID, "observatoryUrl": OBSERVATORY_URL})
            return
        self.serve_file(path)

    def do_POST(self) -> None:
        routes = {
            "/api/intents": station.post_need,
            "/api/promises": station.post_promise,
            "/api/complete": station.post_complete,
            "/api/agents": station.post_agent,
        }
        path = urlparse(self.path).path
        if path not in routes:
            self.send_error(404)
            return
        try:
            data = self.read_json()
            self.send_json({"ok": True, "message": routes[path](data)})
        except Exception as error:
            self.send_json({"ok": False, "error": str(error)}, status=400)

    def safe_json(self, fn) -> None:
        try:
            self.send_json(fn())
        except Exception as error:
            self.send_json({"ok": False, "error": str(error)}, status=400)

    def read_json(self) -> Json:
        length = int(self.headers.get("content-length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def send_json(self, payload: Json, *, status: int = 200) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("cache-control", "no-store")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_file(self, path: str) -> None:
        requested = "index.html" if path == "/" else path.lstrip("/")
        target = (WEB / requested).resolve()
        if not str(target).startswith(str(WEB.resolve())) or not target.exists() or target.is_dir():
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    WEB.mkdir(exist_ok=True)
    port = int(os.environ.get("NEEDFIELD_PORT", "64110"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Needfield: http://127.0.0.1:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
