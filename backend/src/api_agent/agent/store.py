"""保存和恢复 Agent 的本地 JSON 运行产物，并按需渲染报告。

依赖隐私清洗和报告渲染；以 UUID 限定文件名，校验冻结快照哈希后原子替换，
不持有运行任务，也不重放中断前的请求。
"""

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

from api_agent.agent.report import render_report
from api_agent.infrastructure.privacy import Context

logger = logging.getLogger("api_agent")


def _atomic_replace(source: str, target: Path) -> None:
    """原子替换目标文件；在 Windows NTFS 遇到瞬时句柄占用（WinError 5）时做极短退避重试。"""
    for attempt in range(6):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt >= 5:
                raise
            time.sleep(0.005 * (2**attempt))


class AgentStore:
    """管理单个产物目录中的运行 JSON，校验 ID、快照完整性与恢复记账。"""

    def __init__(self, root: Path):
        """解析并保留产物目录的绝对边界；实际目录在首次保存时创建。"""
        self.root = root.resolve()
        self._locks_guard = threading.Lock()
        self._id_locks: dict[str, threading.RLock] = {}

    def _lock_for(self, run_id: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._id_locks.get(run_id)
            if lock is None:
                lock = threading.RLock()
                self._id_locks[run_id] = lock
            return lock

    def path(self, run_id: str) -> Path:
        """将规范 UUID 转为本目录中的 JSON 路径；无效 ID 或越界抛 ValueError。"""
        if str(uuid.UUID(run_id)) != run_id:
            raise ValueError("invalid_agent_run_id")
        path = (self.root / f"{run_id}.json").resolve()
        if path.parent != self.root:
            raise ValueError("invalid_agent_run_id")
        return path

    def save(self, record: dict, *, pre_cleaned: bool = False):
        """校验冻结快照哈希，清洗追加字段后刷盘并原子替换运行 JSON。

        快照已被修改时抛 ValueError；当调用方（如 ``AgentRuntime``/``TaskManager``）
        已使用含秘密池的 ``Context`` 清洗全部新增字段时可传 ``pre_cleaned=True``，
        跳过对历史累计结果的重复 O(N) 整树正则扫描。
        """
        path = self.path(record["id"])
        encoded = json.dumps(record["snapshot"], sort_keys=True, ensure_ascii=True).encode()
        if hashlib.sha256(encoded).hexdigest() != record["snapshot_sha256"]:
            raise ValueError("agent_snapshot_modified")
        if pre_cleaned:
            safe = {**record, "id": path.stem}
        else:
            safe = Context().clean({k: v for k, v in record.items() if k not in {"id", "snapshot"}})
            safe["id"] = path.stem
            safe["snapshot"] = record["snapshot"]
        self.root.mkdir(parents=True, exist_ok=True)
        with self._lock_for(path.stem):
            descriptor, temporary = tempfile.mkstemp(
                dir=self.root, prefix=f".{path.stem}-", suffix=".tmp"
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    json.dump(safe, handle, ensure_ascii=False, allow_nan=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                _atomic_replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)

    def read(self, run_id: str) -> dict:
        """Read by canonical filename, recovering IDs altered by older privacy filtering."""
        path = self.path(run_id)
        with self._lock_for(path.stem):
            with path.open(encoding="utf-8") as handle:
                record = json.load(handle)
        record["id"] = run_id
        return record

    def report(self, run_id: str) -> str:
        """读取指定运行并返回 Markdown 报告；沿用读取与渲染过程的错误。"""
        return render_report(self.read(run_id))

    def delete(self, run_id: str) -> bool:
        """删除一次编排运行的 JSON 证据。

        作用：让历史列表和其它两类记录一样可清理。
        实现：先经 ``path`` 校验规范 UUID 并确认落在本目录内（防目录穿越），
        文件不存在返回 False 交由调用方决定 404，删除本身失败向上抛。
        运行中的记录不应到这里——调用方须先确认它已到终态。
        """
        path = self.path(run_id)
        with self._lock_for(path.stem):
            if not path.is_file():
                return False
            path.unlink()
        with self._locks_guard:
            self._id_locks.pop(path.stem, None)
        return True

    def recover(self):
        """把目录内 queued/running 记录标记为中断，保守结算在途预算；损坏文件跳过。"""
        for path in self.root.glob("*.json"):
            try:
                record = self.read(path.stem)
            except (ValueError, OSError):
                logger.warning("Skipping corrupt agent artifact during recovery: %s", path.name)
                continue
            if record.get("status") not in {"queued", "running"}:
                continue
            record.update(status="interrupted", stop_reason="interrupted", report_status="partial")
            for kind in ("target_http", "model_call"):
                budget = record["budget"][kind]
                if kind == "target_http":
                    budget["unknown_requests"] += budget["reserved"]
                budget["consumed"] += budget["reserved"]
                budget["reserved"] = 0
            for call in record["model_calls"]:
                if call["status"] == "dispatching":
                    call["status"] = "unknown"
            self.save(record)
