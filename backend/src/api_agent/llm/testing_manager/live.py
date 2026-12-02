"""运行中模型探测任务的内存实时视图、状态色调映射与子用例回放链接块构造。"""

from __future__ import annotations

import asyncio
import copy
from typing import Any

__all__ = [
    "LiveModelTestRun",
    "build_case_link_block",
    "status_tone",
]


def status_tone(status: str) -> str:
    """将模型子用例状态映射为统一的展示色调标签。"""
    if status in {"available", "supported"}:
        return "success"
    if status in {"partial", "inferred", "unsupported"}:
        return "warning"
    if status in {"unavailable", "error"}:
        return "danger"
    return "neutral"


def build_case_link_block(
    *,
    run_id: str,
    case_id: str,
    round_index: int,
    label: str,
    status: str,
) -> dict[str, Any]:
    """构造与全站统一契约一致的模型测试子用例回放链接块。"""
    return {
        "type": "case_link",
        "scope": "model_testing",
        "history_id": run_id,
        "case_id": case_id,
        "round": round_index,
        "label": label,
        "status": status,
        "tone": status_tone(status),
    }


class LiveModelTestRun:
    """运行中模型探测任务的内存实时视图与唤醒信号（绝不持有任何明文密钥）。"""

    def __init__(self, initial_detail: dict[str, Any]) -> None:
        self.run_id: str = initial_detail["id"]
        self.record: dict[str, Any] = copy.deepcopy(initial_detail)
        self.stage: str = "executing"
        self.current_round: int = 0
        self.current_models: list[str] = []
        self.cooldown_remaining_ms: int | None = None
        target_count = len(initial_detail.get("target_models") or [])
        total_rounds = int(initial_detail.get("total_rounds") or 1)
        self.total_cases: int = max(0, target_count * total_rounds)
        self.changed: asyncio.Event = asyncio.Event()
        self.terminal: bool = initial_detail.get("status") not in {"queued", "running"}

    def notify(self) -> None:
        self.changed.set()
        self.changed = asyncio.Event()

    def snapshot_frame(self, *, sent_cases: int = 0) -> dict[str, Any]:
        """构造增量或全量回放帧（仅含脱敏快照与新增子用例）。"""
        sub_cases = self.record.get("sub_cases") or []
        return {
            "run_id": self.run_id,
            "title": self.record.get("title"),
            "source": self.record.get("source"),
            "badge": self.record.get("badge"),
            "status": self.record.get("status"),
            "stage": self.stage,
            "base_url": self.record.get("base_url"),
            "protocol": self.record.get("protocol"),
            "resolved_protocol": self.record.get("resolved_protocol"),
            "current_round": self.current_round,
            "total_rounds": int(self.record.get("total_rounds") or 1),
            "completed_rounds": int(self.record.get("completed_rounds") or 0),
            "cooldown_ms": int(self.record.get("cooldown_ms") or 0),
            "cooldown_remaining_ms": self.cooldown_remaining_ms,
            "current_models": list(self.current_models),
            "completed_cases": len(sub_cases),
            "total_cases": self.total_cases,
            "models_snapshot": copy.deepcopy(self.record.get("models_snapshot") or []),
            "new_sub_cases": copy.deepcopy(sub_cases[sent_cases:]),
            "summary": copy.deepcopy(self.record.get("summary")),
            "summary_text": self.record.get("summary_text"),
            "error_message": self.record.get("error_message"),
        }

    def active_item(self) -> dict[str, Any]:
        """生成跨页切回重连所需的活跃任务摘要项。"""
        sub_cases = self.record.get("sub_cases") or []
        return {
            "id": self.run_id,
            "title": self.record.get("title"),
            "source": self.record.get("source"),
            "badge": self.record.get("badge"),
            "status": self.record.get("status"),
            "stage": self.stage,
            "base_url": self.record.get("base_url"),
            "protocol": self.record.get("protocol"),
            "resolved_protocol": self.record.get("resolved_protocol"),
            "target_models": list(self.record.get("target_models") or []),
            "checks": list(self.record.get("checks") or []),
            "current_round": self.current_round,
            "total_rounds": int(self.record.get("total_rounds") or 1),
            "completed_rounds": int(self.record.get("completed_rounds") or 0),
            "cooldown_ms": int(self.record.get("cooldown_ms") or 0),
            "cooldown_remaining_ms": self.cooldown_remaining_ms,
            "current_models": list(self.current_models),
            "completed_cases": len(sub_cases),
            "total_cases": self.total_cases,
            "started_at": self.record.get("started_at"),
            "created_at": self.record.get("created_at"),
        }
