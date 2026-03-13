#!/usr/bin/env python3
from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import traceback
from collections import Counter
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from admissions_monitor import OUTPUT_DIR, load_state, run_collection_pipeline


ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
FEED_FILE = OUTPUT_DIR / "dashboard.json"
META_FILE = OUTPUT_DIR / "service_state.json"


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def app_timezone() -> ZoneInfo:
    raw = os.getenv("APP_TIMEZONE", os.getenv("TZ", "Asia/Shanghai")).strip() or "Asia/Shanghai"
    try:
        return ZoneInfo(raw)
    except Exception:
        return ZoneInfo("Asia/Shanghai")


def split_pipe(value: str) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(" | ") if part.strip()]


def parse_timestamp(value: str, tz: ZoneInfo) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def normalize_item(row: dict, tz: ZoneInfo) -> dict:
    item = dict(row)
    item["matched_terms"] = list(item.get("matched_terms", []))
    item["sources"] = list(item.get("sources", []))
    item["queries"] = list(item.get("queries", []))
    item["teacher_list"] = split_pipe(item.get("teacher", ""))
    item["contact_list"] = split_pipe(item.get("contact", ""))
    item["research_direction_list"] = split_pipe(item.get("research_direction", ""))
    first_seen = parse_timestamp(item["first_seen_at"], tz)
    last_seen = parse_timestamp(item["last_seen_at"], tz)
    item["first_seen_at"] = first_seen.isoformat(timespec="seconds")
    item["last_seen_at"] = last_seen.isoformat(timespec="seconds")
    item["first_seen_label"] = first_seen.strftime("%Y-%m-%d %H:%M")
    item["last_seen_label"] = last_seen.strftime("%Y-%m-%d %H:%M")
    item["first_seen_date"] = first_seen.date().isoformat()
    item["last_seen_date"] = last_seen.date().isoformat()
    return item


def build_categories(items: list[dict]) -> dict[str, list[dict[str, object]]]:
    platform_counts = Counter(item["platform"] for item in items if item.get("platform"))
    school_counts = Counter(item["school"] for item in items if item.get("school"))
    teacher_counts = Counter()
    for item in items:
        for teacher in item.get("teacher_list", []):
            teacher_counts[teacher] += 1

    def format_counter(counter: Counter, limit: int | None = None) -> list[dict[str, object]]:
        rows = [{"name": name, "count": count} for name, count in counter.most_common(limit)]
        return rows

    return {
        "platforms": format_counter(platform_counts),
        "schools": format_counter(school_counts, limit=12),
        "teachers": format_counter(teacher_counts, limit=12),
    }


def query_matches(item: dict, query: str) -> bool:
    if not query:
        return True
    haystack = " ".join(
        [
            item.get("title", ""),
            item.get("snippet", ""),
            item.get("teacher", ""),
            item.get("school", ""),
            item.get("contact", ""),
            item.get("research_direction", ""),
            item.get("details", ""),
            " ".join(item.get("matched_terms", [])),
            " ".join(item.get("queries", [])),
        ]
    ).lower()
    terms = [term for term in re.split(r"\s+", query.strip().lower()) if term]
    if not terms:
        return True
    return all(term in haystack for term in terms)


def filter_items(items: list[dict], params: dict[str, str]) -> list[dict]:
    query = params.get("q", "").strip()
    platform = params.get("platform", "").strip().lower()
    school = params.get("school", "").strip()
    teacher = params.get("teacher", "").strip().lower()

    filtered: list[dict] = []
    for item in items:
        if platform and item.get("platform", "").lower() != platform:
            continue
        if school and item.get("school", "") != school:
            continue
        if teacher and teacher not in item.get("teacher", "").lower():
            continue
        if not query_matches(item, query):
            continue
        filtered.append(item)
    return filtered


def paginate_items(items: list[dict], page: int, page_size: int) -> tuple[list[dict], dict[str, int]]:
    total = len(items)
    safe_page_size = max(1, min(page_size, 100))
    safe_page = max(1, page)
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    page_items = items[start:end]
    total_pages = (total + safe_page_size - 1) // safe_page_size if total else 1
    return page_items, {
        "page": safe_page,
        "page_size": safe_page_size,
        "total": total,
        "total_pages": total_pages,
    }


class AppState:
    def __init__(self) -> None:
        self.tz = app_timezone()
        self.schedule_hour = env_int("SCHEDULE_HOUR", 9)
        self.schedule_minute = env_int("SCHEDULE_MINUTE", 0)
        self.enable_scheduler = env_bool("ENABLE_SCHEDULER", True)
        self.auto_refresh_on_start = env_bool("AUTO_REFRESH_ON_START", False)
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.refreshing = False
        self.last_refresh_started_at = ""
        self.last_refresh_completed_at = ""
        self.last_refresh_error = ""
        self.last_refresh_source = ""
        self.last_refresh_stats: dict[str, object] = {}
        self.last_scheduled_date = ""
        self._load_meta()
        self.dashboard = self._build_dashboard_from_state()
        self._persist_dashboard()
        if self.auto_refresh_on_start:
            self.trigger_refresh("startup")
        if self.enable_scheduler:
            self.scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
            self.scheduler_thread.start()

    def _load_rows(self) -> list[dict]:
        state = load_state()
        return sorted(
            state.values(),
            key=lambda row: (row.get("first_seen_at", ""), row.get("score", 0)),
            reverse=True,
        )

    def _build_dashboard(self, rows: list[dict], generated_at: datetime | None = None) -> dict:
        now = generated_at or datetime.now(self.tz)
        today_key = now.date().isoformat()
        normalized = [normalize_item(row, self.tz) for row in rows]
        today_items = [item for item in normalized if item["first_seen_date"] == today_key]
        history_items = [item for item in normalized if item["first_seen_date"] != today_key]
        categories = build_categories(normalized)
        return {
            "generated_at": now.isoformat(timespec="seconds"),
            "today_key": today_key,
            "summary": {
                "total": len(normalized),
                "today_count": len(today_items),
                "history_count": len(history_items),
                "platform_count": len(categories["platforms"]),
                "school_count": len(categories["schools"]),
            },
            "categories": categories,
            "today_items": today_items,
            "history_items": history_items,
            "all_items": normalized,
        }

    def _build_dashboard_from_state(self) -> dict:
        return self._build_dashboard(self._load_rows())

    def _persist_dashboard(self) -> None:
        OUTPUT_DIR.mkdir(exist_ok=True)
        FEED_FILE.write_text(
            json.dumps(self.dashboard, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _load_meta(self) -> None:
        if not META_FILE.exists():
            return
        try:
            payload = json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        self.last_refresh_started_at = payload.get("last_refresh_started_at", "")
        self.last_refresh_completed_at = payload.get("last_refresh_completed_at", "")
        self.last_refresh_error = payload.get("last_refresh_error", "")
        self.last_refresh_source = payload.get("last_refresh_source", "")
        self.last_refresh_stats = dict(payload.get("last_refresh_stats", {}))
        self.last_scheduled_date = payload.get("last_scheduled_date", "")

    def _persist_meta(self) -> None:
        OUTPUT_DIR.mkdir(exist_ok=True)
        META_FILE.write_text(
            json.dumps(
                {
                    "last_refresh_started_at": self.last_refresh_started_at,
                    "last_refresh_completed_at": self.last_refresh_completed_at,
                    "last_refresh_error": self.last_refresh_error,
                    "last_refresh_source": self.last_refresh_source,
                    "last_refresh_stats": self.last_refresh_stats,
                    "last_scheduled_date": self.last_scheduled_date,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "dashboard": self.dashboard,
                "refreshing": self.refreshing,
                "last_refresh_started_at": self.last_refresh_started_at,
                "last_refresh_completed_at": self.last_refresh_completed_at,
                "last_refresh_error": self.last_refresh_error,
                "last_refresh_source": self.last_refresh_source,
                "last_refresh_stats": dict(self.last_refresh_stats),
                "next_run_at": self.next_run_at(),
                "scheduler_enabled": self.enable_scheduler,
            }

    def next_run_at(self) -> str:
        if not self.enable_scheduler:
            return ""
        now = datetime.now(self.tz)
        next_run = now.replace(
            hour=self.schedule_hour,
            minute=self.schedule_minute,
            second=0,
            microsecond=0,
        )
        if next_run <= now:
            next_run += timedelta(days=1)
        return next_run.isoformat(timespec="seconds")

    def trigger_refresh(self, source: str) -> bool:
        with self.lock:
            if self.refreshing:
                return False
            self.refreshing = True
            self.last_refresh_started_at = datetime.now(self.tz).isoformat(timespec="seconds")
            self.last_refresh_error = ""
            self.last_refresh_source = source
            self._persist_meta()

        worker = threading.Thread(target=self._refresh_worker, args=(source,), daemon=True)
        worker.start()
        return True

    def _refresh_worker(self, source: str) -> None:
        stats: dict[str, object] = {}
        error = ""
        try:
            result = run_collection_pipeline()
            all_rows = result["all_rows"]
            new_rows = result["new_rows"]
            stats = {
                "source": source,
                "total": len(all_rows),
                "new": len(new_rows),
            }
            with self.lock:
                self.dashboard = self._build_dashboard(all_rows, generated_at=datetime.now(self.tz))
                self.last_refresh_stats = stats
                self.last_refresh_completed_at = datetime.now(self.tz).isoformat(timespec="seconds")
                self._persist_dashboard()
                self._persist_meta()
        except Exception:
            error = traceback.format_exc(limit=6)
        finally:
            with self.lock:
                self.refreshing = False
                if error:
                    self.last_refresh_error = error
                    self.last_refresh_completed_at = datetime.now(self.tz).isoformat(timespec="seconds")
                self._persist_meta()

    def _scheduler_loop(self) -> None:
        while not self.stop_event.wait(20):
            now = datetime.now(self.tz)
            today_key = now.date().isoformat()
            if self.last_scheduled_date == today_key:
                continue
            if (now.hour, now.minute) < (self.schedule_hour, self.schedule_minute):
                continue
            if self.trigger_refresh("schedule"):
                with self.lock:
                    self.last_scheduled_date = today_key
                    self._persist_meta()


class OfferSeekerHandler(BaseHTTPRequestHandler):
    server_version = "OfferSeekerHTTP/1.0"

    @property
    def app_state(self) -> AppState:
        return self.server.app_state  # type: ignore[attr-defined]

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/status":
            self._handle_status()
            return
        if parsed.path == "/api/items":
            self._handle_items(parsed.query)
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/refresh":
            self._handle_refresh()
            return
        self._json_response({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def _handle_status(self) -> None:
        snapshot = self.app_state.snapshot()
        dashboard = snapshot["dashboard"]
        payload = {
            "refreshing": snapshot["refreshing"],
            "last_refresh_started_at": snapshot["last_refresh_started_at"],
            "last_refresh_completed_at": snapshot["last_refresh_completed_at"],
            "last_refresh_error": snapshot["last_refresh_error"],
            "last_refresh_source": snapshot["last_refresh_source"],
            "last_refresh_stats": snapshot["last_refresh_stats"],
            "next_run_at": snapshot["next_run_at"],
            "scheduler_enabled": snapshot["scheduler_enabled"],
            "generated_at": dashboard["generated_at"],
            "today_key": dashboard["today_key"],
            "summary": dashboard["summary"],
            "categories": dashboard["categories"],
        }
        self._json_response(payload)

    def _handle_items(self, raw_query: str) -> None:
        params = parse_qs(raw_query, keep_blank_values=False)
        view = (params.get("view", ["today"])[0] or "today").strip().lower()
        page = env_int_from_params(params.get("page", ["1"])[0], 1)
        page_size = env_int_from_params(params.get("page_size", ["20"])[0], 20)
        filter_params = {
            "q": params.get("q", [""])[0],
            "platform": params.get("platform", [""])[0],
            "school": params.get("school", [""])[0],
            "teacher": params.get("teacher", [""])[0],
        }

        dashboard = self.app_state.snapshot()["dashboard"]
        if view == "history":
            source_items = dashboard["history_items"]
        elif view == "all":
            source_items = dashboard["all_items"]
        else:
            view = "today"
            source_items = dashboard["today_items"]

        filtered = filter_items(source_items, filter_params)
        page_items, pagination = paginate_items(filtered, page, page_size)
        self._json_response(
            {
                "view": view,
                "filters": filter_params,
                "pagination": pagination,
                "items": page_items,
            }
        )

    def _handle_refresh(self) -> None:
        started = self.app_state.trigger_refresh("manual")
        self._json_response({"started": started}, status=HTTPStatus.ACCEPTED)

    def _serve_static(self, raw_path: str) -> None:
        relative = "index.html" if raw_path in {"", "/"} else raw_path.lstrip("/")
        target = (WEB_DIR / relative).resolve()
        web_root = WEB_DIR.resolve()
        if web_root not in target.parents and target != web_root:
            self._json_response({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        if not target.exists() or not target.is_file():
            self._json_response({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        mime_type, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _json_response(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        timestamp = datetime.now(app_timezone()).strftime("%Y-%m-%d %H:%M:%S")
        message = "%s - - [%s] %s\n" % (self.address_string(), timestamp, fmt % args)
        print(message, end="", flush=True)


def env_int_from_params(raw: str, default: int) -> int:
    try:
        return int(raw)
    except ValueError:
        return default


def main() -> int:
    host = os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = env_int("PORT", 8000)
    app_state = AppState()
    httpd = ThreadingHTTPServer((host, port), OfferSeekerHandler)
    httpd.app_state = app_state  # type: ignore[attr-defined]
    print(f"OfferSeeker server listening on http://{host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app_state.stop_event.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
