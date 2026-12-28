"""本地异步长任务调度器 (JobManager)。

纯 Python 标准库实现（零 Redis/Celery 依赖）：
- ThreadPoolExecutor(max_workers=2) 限制并发重任务；
- 每任务独立 threading.Event 取消标志与活跃子进程句柄表，秒级中止；
- 订阅队列驱动 SSE 实时进度流 (/api/jobs/{id}/events)，并支持 GET /api/jobs/{id} 轮询兜底；
- 原子写入 <base_out_dir>/jobs_index.json，服务重启与面板刷新后保留历史记录。
"""

from __future__ import annotations

import json
import os
import queue
import secrets
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

JobKind = Literal["ai_codegen", "ai_shell", "gen_form", "plan_jig"]
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


class JobCancelledError(RuntimeError):
    """任务已被用户或服务退出中止。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _terminate_proc(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass


class _JobEntry:
    __slots__ = ("record", "cancel_event", "procs", "subscribers", "result", "t0")

    def __init__(self, record: dict[str, Any]) -> None:
        self.record = record
        self.cancel_event = threading.Event()
        self.procs: set[subprocess.Popen[Any]] = set()
        self.subscribers: list[queue.Queue[dict[str, Any] | None]] = []
        self.result: dict[str, Any] | None = None
        self.t0: float = time.monotonic()


class JobManager:
    """线程安全的本地重任务管理器。"""

    def __init__(
        self,
        base_out_dir: Path,
        *,
        max_workers: int = 2,
        max_history: int = 50,
    ) -> None:
        self.base_out_dir = Path(base_out_dir).resolve()
        self.base_out_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.base_out_dir / "jobs_index.json"
        self.max_workers = max(1, int(max_workers))
        self.max_history = max(5, int(max_history))
        self._lock = threading.RLock()
        self._entries: dict[str, _JobEntry] = {}
        self._history_order: list[str] = []
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="jigjob")
        self._shutting_down = False
        self._load_index()

    def _load_index(self) -> None:
        if not self.index_path.exists():
            return
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except Exception:
            return
        items = raw.get("jobs", []) if isinstance(raw, dict) else []
        if not isinstance(items, list):
            return
        with self._lock:
            for item in items[: self.max_history]:
                if not isinstance(item, dict) or not item.get("job_id"):
                    continue
                rec = dict(item)
                # 服务重启后遗留的 queued/running 任务视为已中断
                if rec.get("status") not in TERMINAL_STATUSES:
                    rec["status"] = "cancelled"
                    rec["stage"] = "interrupted"
                    rec["message"] = "服务重启，任务已中止"
                    rec["finished_at"] = rec.get("finished_at") or _now_iso()
                jid = str(rec["job_id"])
                entry = _JobEntry(rec)
                self._entries[jid] = entry
                if jid not in self._history_order:
                    self._history_order.append(jid)

    def _save_index_locked(self) -> None:
        serializable: list[dict[str, Any]] = []
        for jid in self._history_order[: self.max_history]:
            entry = self._entries.get(jid)
            if entry is None:
                continue
            r = entry.record
            serializable.append(
                {
                    "job_id": r["job_id"],
                    "kind": r["kind"],
                    "status": r["status"],
                    "stage": r.get("stage", ""),
                    "progress_pct": int(r.get("progress_pct", 0)),
                    "message": r.get("message", ""),
                    "created_at": r.get("created_at", ""),
                    "started_at": r.get("started_at"),
                    "finished_at": r.get("finished_at"),
                    "elapsed_ms": int(r.get("elapsed_ms", 0)),
                    "project_name": r.get("project_name", ""),
                    "prompt": str(r.get("prompt", ""))[:240],
                    "output_dir": r.get("output_dir"),
                    "preview_png": r.get("preview_png"),
                    "viewer_bundle": r.get("viewer_bundle"),
                    "attempts_summary": r.get("attempts_summary") or [],
                    "files": r.get("files") or [],
                    "error": r.get("error"),
                }
            )
        payload = {"version": 1, "updated_at": _now_iso(), "jobs": serializable}
        tmp = self.index_path.with_suffix(".json.tmp")
        try:
            self.base_out_dir.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.index_path)
        except OSError:
            pass

    def _broadcast_locked(self, entry: _JobEntry, event_name: str, data: dict[str, Any]) -> None:
        packet = {"event": event_name, "data": data}
        dead: list[queue.Queue[dict[str, Any] | None]] = []
        for q in entry.subscribers:
            try:
                q.put_nowait(packet)
            except queue.Full:
                dead.append(q)
        for q in dead:
            try:
                entry.subscribers.remove(q)
            except ValueError:
                pass
        if data.get("status") in TERMINAL_STATUSES:
            for q in entry.subscribers:
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass

    def _snapshot_locked(self, entry: _JobEntry, *, include_result: bool = False) -> dict[str, Any]:
        snap = dict(entry.record)
        snap["has_thumb"] = bool(self._resolve_thumb_locked(entry))
        if include_result and entry.result is not None:
            snap["result"] = entry.result
        return snap

    def _resolve_thumb_locked(self, entry: _JobEntry) -> Path | None:
        raw = entry.record.get("preview_png")
        if not raw:
            return None
        try:
            p = Path(str(raw)).resolve()
        except OSError:
            return None
        if not p.is_relative_to(self.base_out_dir):
            return None
        if not p.exists() or not p.is_file():
            return None
        return p

    def get_thumbnail_path(self, job_id: str) -> Path | None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return None
            return self._resolve_thumb_locked(entry)

    def get_job(self, job_id: str, *, include_result: bool = True) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return None
            return self._snapshot_locked(entry, include_result=include_result)

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for jid in self._history_order[: max(1, min(limit, self.max_history))]:
                entry = self._entries.get(jid)
                if entry is not None:
                    out.append(self._snapshot_locked(entry, include_result=False))
            return out

    def get_attempt_code(self, job_id: str, attempt_index: int) -> str | None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return None
            if entry.result and isinstance(entry.result.get("attempts"), list):
                for att in entry.result["attempts"]:
                    if int(att.get("attempt_index", -1)) == int(attempt_index) and att.get("code"):
                        return str(att["code"])
            out_dir = entry.record.get("output_dir")
        if out_dir:
            p = Path(str(out_dir)).resolve()
            if p.is_relative_to(self.base_out_dir):
                for candidate in (
                    p / f"attempt_{int(attempt_index):02d}" / "script.py",
                    p / f"attempt_{int(attempt_index)}" / "script.py",
                    p / "final_shell.py",
                ):
                    if candidate.exists() and candidate.is_file():
                        return candidate.read_text(encoding="utf-8", errors="replace")
        return None

    def register_process(self, job_id: str, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return
            entry.procs.add(proc)
            should_kill = entry.cancel_event.is_set()
        if should_kill:
            _terminate_proc(proc)

    def unregister_process(self, job_id: str, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is not None:
                entry.procs.discard(proc)

    def update_progress(
        self,
        job_id: str,
        stage: str,
        pct: int,
        message: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return
            if entry.cancel_event.is_set():
                raise JobCancelledError("任务已中止")
            entry.record["stage"] = str(stage)
            entry.record["progress_pct"] = max(0, min(100, int(pct)))
            entry.record["message"] = str(message)
            entry.record["elapsed_ms"] = int((time.monotonic() - entry.t0) * 1000)
            if extra:
                for k in ("preview_png", "output_dir", "attempts_summary"):
                    if k in extra and extra[k] is not None:
                        entry.record[k] = extra[k]
            snap = self._snapshot_locked(entry, include_result=False)
            self._broadcast_locked(entry, "progress", snap)

    def subscribe(self, job_id: str) -> queue.Queue[dict[str, Any] | None] | None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return None
            q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=128)
            snap = self._snapshot_locked(entry, include_result=entry.record["status"] in TERMINAL_STATUSES)
            ev = "done" if entry.record["status"] in TERMINAL_STATUSES else "progress"
            q.put_nowait({"event": ev, "data": snap})
            if entry.record["status"] in TERMINAL_STATUSES:
                q.put_nowait(None)
            else:
                entry.subscribers.append(q)
            return q

    def unsubscribe(self, job_id: str, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return
            try:
                entry.subscribers.remove(q)
            except ValueError:
                pass

    def submit(
        self,
        kind: JobKind,
        worker_fn: Callable[[str, threading.Event, Callable[..., None], Callable[..., None], Callable[..., None]], dict[str, Any]],
        *,
        project_name: str = "",
        prompt: str = "",
    ) -> dict[str, Any]:
        job_id = secrets.token_hex(8)
        record: dict[str, Any] = {
            "job_id": job_id,
            "kind": kind,
            "status": "queued",
            "stage": "queued",
            "progress_pct": 0,
            "message": "排队等待执行…",
            "created_at": _now_iso(),
            "started_at": None,
            "finished_at": None,
            "elapsed_ms": 0,
            "project_name": project_name,
            "prompt": prompt[:240],
            "output_dir": None,
            "preview_png": None,
            "viewer_bundle": None,
            "attempts_summary": [],
            "files": [],
            "error": None,
        }
        entry = _JobEntry(record)
        with self._lock:
            self._entries[job_id] = entry
            self._history_order.insert(0, job_id)
            while len(self._history_order) > self.max_history:
                old_id = self._history_order.pop()
                old_entry = self._entries.get(old_id)
                if old_entry and old_entry.record["status"] in TERMINAL_STATUSES:
                    self._entries.pop(old_id, None)
            self._save_index_locked()
            initial_snap = self._snapshot_locked(entry, include_result=False)

        def _runner() -> None:
            with self._lock:
                if entry.cancel_event.is_set() or self._shutting_down:
                    entry.record["status"] = "cancelled"
                    entry.record["stage"] = "cancelled"
                    entry.record["message"] = "任务已中止"
                    entry.record["finished_at"] = _now_iso()
                    entry.record["elapsed_ms"] = int((time.monotonic() - entry.t0) * 1000)
                    self._save_index_locked()
                    self._broadcast_locked(entry, "done", self._snapshot_locked(entry, include_result=False))
                    return
                entry.t0 = time.monotonic()
                entry.record["status"] = "running"
                entry.record["stage"] = "starting"
                entry.record["progress_pct"] = 5
                entry.record["started_at"] = _now_iso()
                entry.record["message"] = "正在启动任务…"
                self._broadcast_locked(entry, "progress", self._snapshot_locked(entry, include_result=False))

            def _progress_cb(stage: str, pct: int, message: str, extra: dict[str, Any] | None = None) -> None:
                self.update_progress(job_id, stage, pct, message, extra)

            def _reg_proc(proc: subprocess.Popen[Any]) -> None:
                self.register_process(job_id, proc)

            def _unreg_proc(proc: subprocess.Popen[Any]) -> None:
                self.unregister_process(job_id, proc)

            try:
                res = worker_fn(job_id, entry.cancel_event, _progress_cb, _reg_proc, _unreg_proc)
                if entry.cancel_event.is_set():
                    raise JobCancelledError("任务已中止")
                with self._lock:
                    entry.result = res
                    entry.record["status"] = "completed"
                    entry.record["stage"] = "done"
                    entry.record["progress_pct"] = 100
                    entry.record["finished_at"] = _now_iso()
                    entry.record["elapsed_ms"] = int((time.monotonic() - entry.t0) * 1000)
                    entry.record["message"] = "任务完成"
                    entry.record["output_dir"] = res.get("output_dir")
                    entry.record["preview_png"] = res.get("preview_png")
                    entry.record["viewer_bundle"] = res.get("viewer_bundle")
                    entry.record["files"] = list(res.get("files") or [])[:16]
                    if isinstance(res.get("attempts"), list):
                        entry.record["attempts_summary"] = [
                            {
                                "attempt_index": int(a.get("attempt_index", 0)),
                                "ok": bool(a.get("ok")),
                                "stage_failed": a.get("stage_failed"),
                                "interference_mm3": float(a.get("interference_mm3", 0.0)),
                                "total_volume_mm3": float(a.get("total_volume_mm3", 0.0)),
                                "elapsed_ms": int(a.get("elapsed_ms", 0)),
                            }
                            for a in res["attempts"][:12]
                        ]
                    if res.get("project_name"):
                        entry.record["project_name"] = str(res["project_name"])
                    self._save_index_locked()
                    done_snap = self._snapshot_locked(entry, include_result=True)
                    self._broadcast_locked(entry, "done", done_snap)
            except JobCancelledError:
                with self._lock:
                    entry.record["status"] = "cancelled"
                    entry.record["stage"] = "cancelled"
                    entry.record["finished_at"] = _now_iso()
                    entry.record["elapsed_ms"] = int((time.monotonic() - entry.t0) * 1000)
                    entry.record["message"] = "任务已中止"
                    self._save_index_locked()
                    self._broadcast_locked(entry, "done", self._snapshot_locked(entry, include_result=False))
            except Exception as exc:
                with self._lock:
                    entry.record["status"] = "cancelled" if entry.cancel_event.is_set() else "failed"
                    entry.record["stage"] = "cancelled" if entry.cancel_event.is_set() else "error"
                    entry.record["finished_at"] = _now_iso()
                    entry.record["elapsed_ms"] = int((time.monotonic() - entry.t0) * 1000)
                    entry.record["error"] = str(exc)
                    entry.record["message"] = "任务已中止" if entry.cancel_event.is_set() else f"任务失败: {exc}"
                    self._save_index_locked()
                    self._broadcast_locked(entry, "done", self._snapshot_locked(entry, include_result=False))
            finally:
                with self._lock:
                    procs = list(entry.procs)
                    entry.procs.clear()
                for proc in procs:
                    _terminate_proc(proc)

        self._executor.submit(_runner)
        return initial_snap

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                return None
            if entry.record["status"] in TERMINAL_STATUSES:
                return self._snapshot_locked(entry, include_result=False)
            entry.cancel_event.set()
            procs = list(entry.procs)
            if entry.record["status"] == "queued":
                entry.record["status"] = "cancelled"
                entry.record["stage"] = "cancelled"
                entry.record["message"] = "排队任务已取消"
                entry.record["finished_at"] = _now_iso()
                self._save_index_locked()
                snap = self._snapshot_locked(entry, include_result=False)
                self._broadcast_locked(entry, "done", snap)
            else:
                entry.record["message"] = "正在中止子进程…"
                snap = self._snapshot_locked(entry, include_result=False)
                self._broadcast_locked(entry, "progress", snap)
        for proc in procs:
            _terminate_proc(proc)
        return snap

    def shutdown(self) -> None:
        with self._lock:
            self._shutting_down = True
            active_entries = [
                e for e in self._entries.values() if e.record["status"] not in TERMINAL_STATUSES
            ]
            procs: list[subprocess.Popen[Any]] = []
            for e in active_entries:
                e.cancel_event.set()
                procs.extend(list(e.procs))
        for p in procs:
            _terminate_proc(p)
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
