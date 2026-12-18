"""项目源码分批文档分析与本机 OpenAPI 导出单元测试。"""

import json

from api_agent.agent.service import AgentService
from api_agent.llm.schemas import ChatCompletionResponse
from api_agent.projects.document_schema import DocumentEndpoint
from api_agent.projects.documents import merge_endpoints, source_batches
from api_agent.projects.local_browser import generate_openapi_for_directory


class SourceModel:
    """从收到的批次清单返回可预测结果，用于核对源码分析与本地 OpenAPI 导出。"""

    model = "document-fixture"

    def __init__(self):
        self.calls = []

    async def chat_completion(self, request):
        payload, _ = json.JSONDecoder().raw_decode(request.messages[1].content)
        self.calls.append(payload)
        endpoints = [
            {
                "method": route["method"],
                "path": route["path"],
                "source_files": [route["file"]],
                "summary": "源码声明的接口",
                "description": "已结合本批源码核对声明。",
                "responses": [{"status": "200", "description": "源码声明的响应"}],
            }
            for route in payload["known_routes"]
        ]
        content = {
            "reviewed_files": list(dict.fromkeys(item["path"] for item in payload["source_files"])),
            "endpoints": endpoints,
            "warnings": [],
        }
        return ChatCompletionResponse(
            id="fixture", model=self.model, content=json.dumps(content), finish_reason="stop"
        )


def python_route(path="/items"):
    """构造扫描器可静态识别的 FastAPI 源文件，不执行导入的项目。"""
    return (
        "from fastapi import FastAPI\napp = FastAPI()\n"
        f"@app.get('{path}')\ndef items():\n    return {{'ok': True}}\n"
    )


async def test_local_browser_writes_openapi_without_source_snapshot(app, settings, tmp_path):
    """generate_openapi_for_directory 仅向项目 API 目录写入 OpenAPI 文件，不保存源码快照。"""
    project = tmp_path / "sample project"
    project.mkdir()
    (project / "app.py").write_text(python_route("/health"), encoding="utf-8")
    model = SourceModel()
    agent = AgentService(settings, model)

    result = await generate_openapi_for_directory(project, settings, app.state.documents, agent)
    assert result["filename"].startswith("openapi") and result["filename"].endswith(".json")
    output = project / "API" / result["filename"]
    assert output.read_text(encoding="utf-8") == result["text"]
    assert "/health" in json.loads(result["text"])["paths"]
    assert not list(app.state.documents.store.root.rglob("*.json"))
    assert len(model.calls) == 1


def test_source_chunks_preserve_all_characters_and_boundary_context():
    """分批边界保留原始字符和相邻上下文，空文件也得到一次处理机会。"""
    content = "first\nsecond\n" + "x" * 20 + "\nlast\n"
    batches = source_batches(
        [{"path": "source.py", "content": content}, {"path": "empty.py", "content": ""}],
        size=12,
    )
    chunks = [item for batch in batches for item in batch if item["path"] == "source.py"]
    assert "".join(item["content"] for item in chunks) == content
    assert chunks[0]["content"] == "first\n"
    assert chunks[1]["preceding_context"] == "first\n"
    assert chunks[0]["following_context"].startswith("second\n")
    assert any(item["path"] == "empty.py" for batch in batches for item in batch)


def test_merge_keeps_boolean_values_and_marks_conflicting_contracts():
    """参数 False 值正确保存，多批相同字段冲突可见且不会静默覆盖前批证据。"""
    first = DocumentEndpoint(
        method="GET",
        path="/items",
        source_files=["first.py"],
        parameters=[{"name": "page", "location": "query", "required": False}],
    ).model_dump()
    second = DocumentEndpoint(
        method="GET",
        path="/items",
        source_files=["second.py"],
        parameters=[{"name": "page", "location": "query", "required": True}],
    ).model_dump()
    result = merge_endpoints([first], [second])[0]
    assert result["parameters"][0]["required"] is False
    assert any("required" in item for item in result["uncertainties"])
    assert result["source_files"] == ["first.py", "second.py"]
