"""探测共享常量、轻量多模态测试载荷、JSON/错误解析与 /responses 回退判定。"""

import json
import struct
from typing import Any

import httpx

__all__ = [
    "ANTHROPIC_STRUCTURED_TOOL_SPEC",
    "ANTHROPIC_TOOL_SPEC",
    "GEMINI_RESPONSE_SCHEMA",
    "GEMINI_TOOL_SPEC",
    "PROBE_JSON_SCHEMA",
    "PROBE_RESPONSES_TOOL_SPEC",
    "PROBE_TOOL_SPEC",
    "TINY_PNG_BASE64",
    "TINY_PNG_DATA_URI",
    "TINY_WAV_BYTES",
    "_MAX_SSE_BYTES",
    "_MAX_SSE_LINES",
    "_should_fallback_responses",
    "extract_error_detail",
    "extract_json_object",
    "is_asr_model",
    "should_fallback_responses",
]

# 1x1 透明 PNG（68 字节），用于最小开销验证视觉输入模态是否被端点接受。
TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
TINY_PNG_DATA_URI = f"data:image/png;base64,{TINY_PNG_BASE64}"

PROBE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"status": {"type": "string"}},
    "required": ["status"],
    "additionalProperties": False,
}

PROBE_TOOL_SPEC = [
    {
        "type": "function",
        "function": {
            "name": "probe_ping",
            "description": "Return a short echo value to verify function calling support.",
            "parameters": {
                "type": "object",
                "properties": {"echo": {"type": "string", "description": "Short token to echo"}},
                "required": ["echo"],
            },
        },
    }
]

PROBE_RESPONSES_TOOL_SPEC = [
    {
        "type": "function",
        "name": "probe_ping",
        "description": "Return a short echo value to verify function calling support.",
        "parameters": {
            "type": "object",
            "properties": {"echo": {"type": "string", "description": "Short token to echo"}},
            "required": ["echo"],
        },
    }
]

ANTHROPIC_TOOL_SPEC = [
    {
        "name": "probe_ping",
        "description": "Return a short echo value to verify tool calling support.",
        "input_schema": {
            "type": "object",
            "properties": {"echo": {"type": "string", "description": "Short token to echo"}},
            "required": ["echo"],
        },
    }
]

ANTHROPIC_STRUCTURED_TOOL_SPEC = [
    {
        "name": "emit_probe",
        "description": "Emit structured JSON status object.",
        "input_schema": PROBE_JSON_SCHEMA,
    }
]

GEMINI_TOOL_SPEC = [
    {
        "functionDeclarations": [
            {
                "name": "probe_ping",
                "description": "Return a short echo value to verify function calling support.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "echo": {"type": "STRING", "description": "Short token to echo"}
                    },
                    "required": ["echo"],
                },
            }
        ]
    }
]

GEMINI_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {"status": {"type": "STRING"}},
    "required": ["status"],
}

_MAX_SSE_LINES = 256
_MAX_SSE_BYTES = 65_536


def _build_tiny_wav_bytes() -> bytes:
    """构造 100ms 8kHz 单声道 16-bit PCM 静音 WAV，用于最小开销探测 ASR 端点。"""
    sample_rate = 8000
    num_samples = 800
    data_size = num_samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00" * data_size)


TINY_WAV_BYTES = _build_tiny_wav_bytes()


def is_asr_model(model_id: str) -> bool:
    """按常见语音识别命名区分 ASR（转写）与 TTS（语音合成）模型。"""
    lower = model_id.lower()
    return any(
        token in lower for token in ("whisper", "transcribe", "paraformer", "asr", "sensevoice")
    )


def extract_json_object(text: str | None) -> dict[str, Any] | None:
    """从模型文本回复中提取 JSON 对象，兼容常见 Markdown 代码围栏。"""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            stripped = "\n".join(lines[1:-1]).strip()
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def should_fallback_responses(resp: httpx.Response) -> bool:
    """判断服务端是否要求改用 OpenAI /responses（Responses API）端点。"""
    if resp.status_code not in {400, 404, 405, 422}:
        return False
    text = (resp.text or "").lower()
    return "chat_completions_disabled" in text or "/responses" in text


def _should_fallback_responses(resp: httpx.Response) -> bool:
    """兼容既有内部引用：委托 ``should_fallback_responses``。"""
    return should_fallback_responses(resp)


def extract_error_detail(resp: httpx.Response, limit: int = 140) -> str | None:
    """提取上游非 200 响应的简短错误原因，过滤换行并截断长度。"""
    candidate: str | None = None
    try:
        payload = resp.json()
    except (ValueError, TypeError):
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or err.get("type")
            if isinstance(msg, str) and msg.strip():
                candidate = msg
        elif isinstance(err, str) and err.strip():
            candidate = err
        if not candidate:
            for key in ("message", "detail"):
                val = payload.get(key)
                if isinstance(val, str) and val.strip():
                    candidate = val
                    break
    if not candidate:
        raw = (resp.text or "").strip()
        if raw:
            candidate = raw
    if not candidate:
        return None
    compact = " ".join(candidate.split())
    if len(compact) > limit:
        return f"{compact[:limit]}…"
    return compact
