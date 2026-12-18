"""End-to-end regression tests for workbench case reuse, per-endpoint counts, LLM normalization,
source-scan parity (Spring + FastAPI + WebSocket + Auth + Compose), diagnostics, and URL validation.
"""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header, Query, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from support.local_server import LocalServer

from api_agent.acceptance.generators import build_deterministic_drafts, select_balanced_drafts
from api_agent.acceptance.models import ProjectCase
from api_agent.acceptance.multi_agent import (
    _extract_json_array,
    _normalize_llm_case_spec,
    run_case_generator_subagent,
    run_workbench_collaborative_test,
)
from api_agent.acceptance.workbench_collab import (
    acquire_project_auth_token_tool,
    diagnose_execution_failures,
    extract_explicit_cases_per_endpoint_from_text,
    has_explicit_case_generation_intent,
    has_reuse_only_case_intent,
    inspect_workbench_test_plan,
    resolve_effective_user_intent_message,
    save_project_test_account_tool,
    set_project_allow_writes_tool,
)
from api_agent.projects.catalog_parser import (
    discover_source_services,
    parse_source_snapshot_catalog,
)
from api_agent.projects.catalog_schemas import CatalogEndpoint, normalize_target_base_url
from api_agent.projects.source import SourceFile, discover_endpoints, scan_directory


def _write_synthetic_crm_repo(root: Path) -> Path:
    """Create a self-contained multi-service Spring Boot + FastAPI CRM repo mirroring CRM阶段2."""
    java_base = root / "crm-backend" / "src" / "main" / "java" / "com" / "elcrm"
    for sub in ("config", "interceptor", "controller", "dto", "vo", "common", "websocket"):
        (java_base / sub).mkdir(parents=True, exist_ok=True)
    (root / "crm-rag-fastAPI").mkdir(parents=True, exist_ok=True)
    (root / "crm-frontend" / "src" / "api").mkdir(parents=True, exist_ok=True)

    (java_base / "common" / "Result.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.common;
            public class Result<T> {
                private String code;
                private String msg;
                private T data;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "dto" / "LoginDTO.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.dto;
            import jakarta.validation.constraints.Email;
            import jakarta.validation.constraints.NotBlank;
            public class LoginDTO {
                @NotBlank
                @Email
                private String email;
                @NotBlank
                private String password;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "dto" / "RegisterDTO.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.dto;
            import jakarta.validation.constraints.Email;
            import jakarta.validation.constraints.NotBlank;
            import jakarta.validation.constraints.Pattern;
            import jakarta.validation.constraints.Size;
            public class RegisterDTO {
                @NotBlank
                @Size(max = 100)
                private String name;
                @NotBlank
                @Email
                private String email;
                @NotBlank
                @Pattern(regexp = "^1[3-9]\\\\d{9}$")
                private String phone;
                @NotBlank
                private String company;
                @NotBlank
                @Size(min = 6, max = 32)
                private String password;
                @NotBlank
                private String confirmPassword;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "dto" / "CustomerDTO.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.dto;
            import jakarta.validation.constraints.Email;
            import jakarta.validation.constraints.NotBlank;
            import jakarta.validation.constraints.Pattern;
            import java.time.LocalDate;
            public class CustomerDTO {
                @NotBlank
                private String name;
                @NotBlank
                private String company;
                @NotBlank
                @Email
                private String email;
                @NotBlank
                @Pattern(regexp = "^1[3-9]\\\\d{9}$")
                private String phone;
                /** 状态：active/potential/inactive */
                private String status;
                private LocalDate lastContact;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "dto" / "CustomerQueryDTO.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.dto;
            public class CustomerQueryDTO {
                private String keyword;
                private Integer pageNum = 1;
                private Integer pageSize = 10;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "vo" / "LoginVO.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.vo;
            import java.util.List;
            public class LoginVO {
                private String token;
                private Long userId;
                private String email;
                private List<String> perms;
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "interceptor" / "LoginInterceptor.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.interceptor;
            import jakarta.servlet.http.HttpServletRequest;
            import jakarta.servlet.http.HttpServletResponse;
            import org.springframework.web.servlet.HandlerInterceptor;
            public class LoginInterceptor implements HandlerInterceptor {
                @Override
                public boolean preHandle(
                        HttpServletRequest request,
                        HttpServletResponse response,
                        Object handler) {
                    String token = request.getHeader("token");
                    if (token == null || token.isEmpty()) {
                        response.setStatus(401);
                        return false;
                    }
                    return true;
                }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "config" / "WebConfig.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.config;
            import com.elcrm.interceptor.LoginInterceptor;
            import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
            import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
            public class WebConfig implements WebMvcConfigurer {
                private LoginInterceptor loginInterceptor;
                @Override
                public void addInterceptors(InterceptorRegistry registry) {
                    registry.addInterceptor(loginInterceptor)
                            .addPathPatterns("/**")
                            .excludePathPatterns(
                                    "/api/user/register",
                                    "/api/user/login",
                                    "/api/ws/**",
                                    "/error");
                }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "websocket" / "ChatHandshakeInterceptor.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.websocket;
            import org.springframework.http.HttpStatus;
            import org.springframework.web.socket.server.HandshakeInterceptor;
            public class ChatHandshakeInterceptor implements HandshakeInterceptor {
                public boolean beforeHandshake(
                        ServerHttpRequest request, ServerHttpResponse response) {
                    String room = queryParams.getFirst("room");
                    String name = queryParams.getFirst("name");
                    String headerToken = request.getHeaders().getFirst("token");
                    String authHeader = request.getHeaders().getFirst("Authorization");
                    String queryToken = queryParams.getFirst("token");
                    String token = headerToken != null ? headerToken : queryToken;
                    if (token != null && !token.isBlank()) {
                        if (!verify(token)) {
                            response.setStatusCode(HttpStatus.UNAUTHORIZED);
                            return false;
                        }
                    }
                    return true;
                }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "websocket" / "ChatWebSocketHandler.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.websocket;
            public class ChatWebSocketHandler {
                public void handle(String type) {
                    if ("ping".equals(type) || "peers".equals(type)) {}
                }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "config" / "WebSocketConfig.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.config;
            import com.elcrm.websocket.ChatHandshakeInterceptor;
            import com.elcrm.websocket.ChatWebSocketHandler;
            import org.springframework.web.socket.config.annotation.WebSocketConfigurer;
            public class WebSocketConfig implements WebSocketConfigurer {
                private ChatWebSocketHandler chatWebSocketHandler;
                private ChatHandshakeInterceptor chatHandshakeInterceptor;
                public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
                    registry.addHandler(chatWebSocketHandler, "/api/ws/chat")
                            .addInterceptors(chatHandshakeInterceptor);
                }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "controller" / "UserController.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.controller;
            import com.elcrm.common.Result;
            import com.elcrm.dto.LoginDTO;
            import com.elcrm.dto.RegisterDTO;
            import com.elcrm.vo.LoginVO;
            import org.springframework.web.bind.annotation.*;
            @RestController
            @RequestMapping("/api/user")
            public class UserController {
                /**
                 * 用户注册
                 * POST /api/user/register
                 */
                @PostMapping("/register")
                public Result<?> register(@RequestBody RegisterDTO dto) { return null; }

                /**
                 * 用户登录
                 * POST /api/user/login
                 */
                @PostMapping("/login")
                public Result<LoginVO> login(@RequestBody LoginDTO dto) { return null; }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "controller" / "CustomerController.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.controller;
            import com.elcrm.common.Result;
            import com.elcrm.dto.CustomerDTO;
            import com.elcrm.dto.CustomerQueryDTO;
            import org.springframework.web.bind.annotation.*;
            @RestController
            @RequestMapping("/api/customer")
            public class CustomerController {
                /**
                 * 多条件分页查询客户列表
                 * GET /api/customer/list?keyword=&pageNum=1&pageSize=10
                 */
                @GetMapping("/list")
                public Result<?> list(CustomerQueryDTO queryDTO) { return null; }

                /**
                 * 根据ID查询客户详情
                 * GET /api/customer/{id}
                 */
                @GetMapping("/{id}")
                public Result<?> getById(@PathVariable Long id) { return null; }

                /**
                 * 新增客户
                 * POST /api/customer
                 */
                @PostMapping
                public Result<?> add(@RequestBody CustomerDTO dto) { return null; }

                /**
                 * 编辑客户
                 * PUT /api/customer/{id}
                 */
                @PutMapping("/{id}")
                public Result<?> update(
                        @PathVariable Long id, @RequestBody CustomerDTO dto) { return null; }

                /**
                 * 软删除客户
                 * DELETE /api/customer/{id}
                 */
                @DeleteMapping("/{id}")
                public Result<?> delete(@PathVariable Long id) { return null; }
            }
            """
        ),
        encoding="utf-8",
    )
    (java_base / "controller" / "ChatController.java").write_text(
        textwrap.dedent(
            """\
            package com.elcrm.controller;
            import org.springframework.http.MediaType;
            import org.springframework.web.bind.annotation.*;
            import reactor.core.publisher.Flux;
            @RestController
            @RequestMapping("/api/chat")
            public class ChatController {
                @GetMapping(value = "/ask/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
                public Flux<String> askStream(@RequestParam String question) { return null; }
            }
            """
        ),
        encoding="utf-8",
    )
    # Parameterized MyBatis XML marker so SEC-SQL-BINDING reports verified
    (root / "crm-backend" / "src" / "main" / "resources").mkdir(parents=True, exist_ok=True)
    (root / "crm-backend" / "src" / "main" / "resources" / "UserMapper.xml").write_text(
        "<mapper><select>SELECT * FROM users WHERE id = #{id}</select></mapper>",
        encoding="utf-8",
    )
    # Frontend API helper and README should NOT trigger SEC-SQL-BINDING false positives
    (root / "crm-frontend" / "src" / "api" / "customer.js").write_text(
        "export const deleteCustomer = (id) => request.delete(`/api/customer/${id}`)\n"
        "// DELETE /api/customer/{id} + id\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# CRM Docs\nDELETE /api/customer/{id}\nUPDATE customer + name\n",
        encoding="utf-8",
    )

    (root / "crm-rag-fastAPI" / "main.py").write_text(
        textwrap.dedent(
            """\
            from fastapi import FastAPI, HTTPException
            from fastapi.responses import StreamingResponse
            from pydantic import BaseModel

            app = FastAPI(title="CRM RAG API")

            class QuestionRequest(BaseModel):
                question: str

            @app.get("/health")
            async def health():
                return {"status": "ok"}

            @app.post("/ask/stream")
            async def ask_stream(request: QuestionRequest):
                \"\"\"流式问答接口，返回 SSE\"\"\"
                if not request.question:
                    raise HTTPException(status_code=400, detail="empty")
                async def gen():
                    yield "data: ok\\n\\n"
                return StreamingResponse(gen(), media_type="text/event-stream")

            @app.post("/ask")
            async def ask(request: QuestionRequest):
                \"\"\"非流式问答接口\"\"\"
                if not request.question:
                    raise HTTPException(status_code=400, detail="empty")
                return {"answer": f"echo:{request.question}"}
            """
        ),
        encoding="utf-8",
    )
    (root / "docker-compose.yml").write_text(
        textwrap.dedent(
            """\
            services:
              crm-rag:
                build:
                  context: ./crm-rag-fastAPI
                ports:
                  - "8002:8000"
              crm-backend:
                build:
                  context: ./crm-backend
                ports:
                  - "8081:8080"
            """
        ),
        encoding="utf-8",
    )
    return root


class _MockLoginReq(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=1)


class _MockRegisterReq(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str = Field(pattern=r"^1[3-9]\d{9}$")
    company: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=6, max_length=32)
    confirmPassword: str = Field(min_length=1)


class _MockCustomerReq(BaseModel):
    name: str = Field(min_length=1)
    company: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str = Field(pattern=r"^1[3-9]\d{9}$")
    status: str | None = "active"
    lastContact: str | None = None


class _MockQuestionReq(BaseModel):
    question: str = Field(min_length=1)


def _build_mock_crm_java_app() -> FastAPI:
    """Mock Spring CRM backend enforcing raw `token` header, DTOs, SSE, and WS."""
    app = FastAPI()
    valid_token = "crm-jwt-token-2026"
    users: dict[str, str] = {}
    customers: dict[int, dict] = {
        1: {
            "id": 1,
            "name": "Alice",
            "company": "Acme",
            "email": "alice@example.com",
            "phone": "13800138000",
            "status": "active",
        }
    }

    def _require_token(token: str | None) -> JSONResponse | None:
        if not token or token != valid_token:
            return JSONResponse(
                {"code": "401", "msg": "未登录，请先登录", "data": None}, status_code=401
            )
        return None

    @app.post("/api/user/register")
    async def register(body: _MockRegisterReq):
        if body.password != body.confirmPassword:
            return JSONResponse(
                {"code": "400", "msg": "两次密码不一致", "data": None}, status_code=400
            )
        users[body.email] = body.password
        return JSONResponse({"code": "200", "msg": "注册成功", "data": None})

    @app.post("/api/user/login")
    async def login(body: _MockLoginReq):
        if body.email in users and users[body.email] == body.password:
            return JSONResponse(
                {
                    "code": "200",
                    "msg": "登录成功",
                    "data": {"token": valid_token, "userId": 1, "email": body.email},
                }
            )
        return JSONResponse({"code": "400", "msg": "邮箱或密码错误", "data": None}, status_code=400)

    @app.get("/api/customer/list")
    async def list_customers(
        keyword: str | None = None,
        pageNum: int = 1,
        pageSize: int = 10,
        token: str | None = Header(default=None),
    ):
        if denied := _require_token(token):
            return denied
        items = list(customers.values())
        if keyword:
            items = [c for c in items if keyword in c["name"]]
        return JSONResponse(
            {"code": "200", "msg": "ok", "data": {"list": items, "total": len(items)}}
        )

    @app.get("/api/customer/{customer_id}")
    async def get_customer(customer_id: int, token: str | None = Header(default=None)):
        if denied := _require_token(token):
            return denied
        item = customers.get(customer_id)
        if not item:
            return JSONResponse({"code": "404", "msg": "客户不存在", "data": None}, status_code=404)
        return JSONResponse({"code": "200", "msg": "ok", "data": item})

    @app.post("/api/customer")
    async def add_customer(body: _MockCustomerReq, token: str | None = Header(default=None)):
        if denied := _require_token(token):
            return denied
        new_id = max(customers) + 1
        customers[new_id] = {"id": new_id, **body.model_dump()}
        return JSONResponse({"code": "200", "msg": "新增成功", "data": {"id": new_id}})

    @app.put("/api/customer/{customer_id}")
    async def update_customer(
        customer_id: int, body: _MockCustomerReq, token: str | None = Header(default=None)
    ):
        if denied := _require_token(token):
            return denied
        customers[customer_id] = {"id": customer_id, **body.model_dump()}
        return JSONResponse({"code": "200", "msg": "编辑成功", "data": None})

    @app.delete("/api/customer/{customer_id}")
    async def delete_customer(customer_id: int, token: str | None = Header(default=None)):
        if denied := _require_token(token):
            return denied
        return JSONResponse({"code": "200", "msg": "删除成功", "data": None})

    @app.get("/api/chat/ask/stream")
    async def chat_stream(
        question: str = Query(..., min_length=1),
        token: str | None = Header(default=None),
    ):
        if denied := _require_token(token):
            return denied

        async def _gen():
            yield f"data: {question}\n\n"
            yield "data: [END]\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @app.websocket("/api/ws/chat")
    async def ws_chat(websocket: WebSocket):
        q_token = websocket.query_params.get("token")
        h_token = websocket.headers.get("token")
        provided = q_token or h_token
        if provided and provided != valid_token:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        try:
            while True:
                msg = await websocket.receive_text()
                await websocket.send_text(json.dumps({"type": "ack", "echo": msg}))
        except Exception:
            pass

    return app


def _build_mock_rag_app() -> FastAPI:
    """Mock Python FastAPI RAG backend enforcing QuestionRequest Pydantic body & SSE."""
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/ask")
    async def ask(body: _MockQuestionReq):
        return {"answer": f"回答：{body.question}"}

    @app.post("/ask/stream")
    async def ask_stream(body: _MockQuestionReq):
        async def _gen():
            yield f"data: {body.question}\n\n"
            yield "data: [END]\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    return app


def test_user_intent_helpers_distinguish_reuse_vs_regeneration_and_counts():
    """Verify Chinese/English user phrasing for reuse-by-default vs explicit regeneration."""
    quick_prompt = (
        "请测试当前勾选的 2 个目标 URL 下的接口（GET /health、POST /ask 等 12 个接口），"
        "复用已有用例，仅对未生成用例的接口首次生成每接口 3 条不重复测试用例并完成执行与总结。"
    )
    assert has_reuse_only_case_intent(quick_prompt) is True
    assert has_explicit_case_generation_intent(quick_prompt) is False
    assert extract_explicit_cases_per_endpoint_from_text(quick_prompt) == 3

    # Plain retest prompts must NEVER trigger regeneration of existing cases
    for prompt in (
        "重新测试接口",
        "再测试一下选中的接口",
        "部分接口是用例生成状态，部分是已测试状态，帮我重新测试接口",
        "不要重新生成接口测试用例，直接测试",
        "无需重新生成用例，测试勾选接口",
    ):
        assert has_explicit_case_generation_intent(prompt) is False, prompt

    # Explicit regeneration or explicit per-endpoint case count MUST trigger regeneration
    for prompt in (
        "重新生成接口测试用例并测试",
        "生成接口测试用例并执行测试",
        "请先生成接口测试用例再测试接口",
        "重新生成所有接口的测试用例并测试",
        "重新生成选中接口的测试用例",
        "测试这些接口，每个接口生成 5 条测试用例",
        "每个接口的测试用例数量设为 6，开始测试",
        "每个接口用例数改为5",
    ):
        assert has_explicit_case_generation_intent(prompt) is True, prompt

    assert extract_explicit_cases_per_endpoint_from_text("每个接口生成 5 条测试用例") == 5
    assert extract_explicit_cases_per_endpoint_from_text("每个接口的测试用例数量设为 6") == 6
    assert extract_explicit_cases_per_endpoint_from_text("每个接口用例数改为5") == 5

    # Multi-turn bare confirmation inherits prior regeneration intent, while a new retest does not
    inherited = resolve_effective_user_intent_message(
        "同意开启写入，继续测试",
        ["重新生成接口测试用例，每个接口生成 5 条并测试", "同意开启写入，继续测试"],
    )
    assert has_explicit_case_generation_intent(inherited) is True
    assert extract_explicit_cases_per_endpoint_from_text(inherited) == 5

    fresh_retest = resolve_effective_user_intent_message(
        "重新测试接口",
        ["重新生成接口测试用例，每个接口生成 5 条并测试", "重新测试接口"],
    )
    assert has_explicit_case_generation_intent(fresh_retest) is False


def test_diagnostics_transport_classification_and_url_validation():
    """Verify request_timeout / transport assertion classification and empty-port URL rejection."""
    diag = diagnose_execution_failures(
        [
            {
                "target_label": "crm-backend",
                "target_url": "http://127.0.0.1:8081",
                "endpoints": [
                    {
                        "endpoint_key": "GET /api/customer/list",
                        "passed": 0,
                        "failed": 1,
                        "skipped": 0,
                        "cases": [
                            {
                                "status": "failed",
                                "category": "functional",
                                "error_kind": "request_timeout",
                                "http_status": None,
                                "rounds": [
                                    {
                                        "status": "failed",
                                        "assertions": [
                                            {
                                                "kind": "transport",
                                                "passed": False,
                                                "message": "request_timeout",
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    )
    assert diag["failed_endpoints"][0]["root_cause"] == "transport_or_service_unreachable"
    assert diag["retryable_case_endpoints"] == []

    with pytest.raises(ValueError):
        normalize_target_base_url("http://127.0.0.1:")
    assert normalize_target_base_url("http://127.0.0.1:8081/") == "http://127.0.0.1:8081"


def test_source_scan_detects_fastapi_depends_and_express_middleware_auth():
    """Verify multi-framework static auth detection beyond Spring."""
    py_file = SourceFile(
        path="app/main.py",
        content=textwrap.dedent(
            """\
            from fastapi import Depends, FastAPI
            from fastapi.security import APIKeyHeader

            api_key_header = APIKeyHeader(name="X-API-Key")
            app = FastAPI()

            def require_api_key(key: str = Depends(api_key_header)):
                return key

            @app.get("/public")
            def public_ep():
                return {"ok": True}

            @app.get("/secret", dependencies=[Depends(require_api_key)])
            def secret_ep():
                return {"secret": 1}
            """
        ),
        sha256="a" * 64,
        size_bytes=100,
    )
    js_file = SourceFile(
        path="server/routes.js",
        content=textwrap.dedent(
            """\
            const express = require('express');
            const app = express();
            app.get('/open', (req, res) => res.json({ ok: true }));
            app.get('/orders', verifyToken, (req, res) => res.json({ items: [] }));
            """
        ),
        sha256="b" * 64,
        size_bytes=100,
    )
    eps = discover_endpoints([py_file, js_file])
    by_path = {ep.path: ep for ep in eps}
    assert by_path["/public"].auth_required is False
    assert by_path["/secret"].auth_required is True
    assert any(s.lower() == "x-api-key" for s in by_path["/secret"].auth_schemes)
    assert by_path["/open"].auth_required is False
    assert by_path["/orders"].auth_required is True


@pytest.mark.asyncio
async def test_case_reuse_policy_and_explicit_regeneration_with_exact_counts(app, client, tmp_path):
    """Requirement 1: Reuse existing cases (both untested '用例生成' and tested '已测试'),
    generate only for missing endpoints, and regenerate with exact count only when asked.
    """
    api = FastAPI()

    @api.get("/health")
    async def health():
        return {"status": "ok"}

    @api.get("/items")
    async def items():
        return {"items": [1, 2]}

    @api.get("/stats")
    async def stats():
        return {"count": 2}

    server = await LocalServer(api).start()
    try:
        spec_yaml = textwrap.dedent(
            f"""\
            openapi: 3.1.0
            info:
              title: Reuse Policy Demo
              version: 1.0.0
            servers:
              - url: {server.base_url}
            paths:
              /health:
                get:
                  summary: 健康检查
                  responses:
                    '200':
                      description: ok
                      content:
                        application/json:
                          schema:
                            type: object
                            properties:
                              status: {{ type: string }}
              /items:
                get:
                  summary: 列表查询
                  responses:
                    '200':
                      description: ok
              /stats:
                get:
                  summary: 统计接口
                  responses:
                    '200':
                      description: ok
            """
        )
        commit = await client.post(
            "/api/projects/import/openapi/commit",
            json={
                "project_name": "ReusePolicyProject",
                "filename": "reuse.yaml",
                "content": spec_yaml,
            },
        )
        assert commit.status_code == 201
        project_id = commit.json()["project"]["id"]
        targets_res = await client.get(f"/api/projects/{project_id}/targets")
        target_id = targets_res.json()[0]["id"]

        # Seed: GET /health = tested ("已测试"); GET /items = generated ("用例生成");
        # GET /stats = missing ("未生成用例").
        first_run = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "target_url_ids": [target_id],
                "endpoint_keys": ["GET /health"],
                "cases_per_endpoint": 2,
                "regenerate": True,
            },
        )
        assert first_run["stage"] == "execution_completed"
        assert first_run["verdict"] == "passed"

        # Generate cases for GET /items without running it ("用例生成" state)
        catalog_res = await client.get(f"/api/projects/{project_id}/catalogs/latest")
        ep_items = next(
            CatalogEndpoint.model_validate(ep)
            for ep in catalog_res.json()["endpoints"]
            if ep["key"] == "GET /items"
        )
        await run_case_generator_subagent(
            app.state.database,
            project_id=project_id,
            catalog_version=1,
            endpoints=[ep_items],
            categories=["functional", "validation", "exception"],
            applied_skills=[],
            cases_per_endpoint=2,
            regenerate=True,
            replace_existing=True,
        )

        async with app.state.database.session() as session:
            before_rows = list(
                (
                    await session.scalars(
                        select(ProjectCase).where(ProjectCase.project_id == project_id)
                    )
                ).all()
            )
        health_ids_before = {c.id for c in before_rows if c.endpoint_key == "GET /health"}
        items_ids_before = {c.id for c in before_rows if c.endpoint_key == "GET /items"}
        stats_ids_before = {c.id for c in before_rows if c.endpoint_key == "GET /stats"}
        assert len(health_ids_before) == 2
        assert len(items_ids_before) == 2
        assert len(stats_ids_before) == 0

        # 1) Retest ALL 3 endpoints without explicit regeneration
        # (even if the model passes regenerate=True)
        retest_res = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "target_url_ids": [target_id],
                "endpoint_keys": ["GET /health", "GET /items", "GET /stats"],
                "cases_per_endpoint": 4,
                "regenerate": True,
            },
            latest_user_message=(
                "请测试当前勾选的 1 个目标 URL 下的接口，复用已有用例，"
                "仅对未生成用例的接口首次生成每接口 3 条不重复测试用例并完成执行与总结。"
            ),
        )
        assert retest_res["stage"] == "execution_completed", retest_res
        assert retest_res["verdict"] == "passed"
        assert retest_res["subagent"]["regenerated"] is False
        assert retest_res["subagent"]["reused_endpoint_count"] == 2
        assert retest_res["subagent"]["generated_endpoint_count"] == 1

        async with app.state.database.session() as session:
            after_retest = list(
                (
                    await session.scalars(
                        select(ProjectCase).where(ProjectCase.project_id == project_id)
                    )
                ).all()
            )
        assert {c.id for c in after_retest if c.endpoint_key == "GET /health"} == health_ids_before
        assert {c.id for c in after_retest if c.endpoint_key == "GET /items"} == items_ids_before
        stats_ids_after = {c.id for c in after_retest if c.endpoint_key == "GET /stats"}
        assert len(stats_ids_after) == 3

        # 2) Explicit regeneration with per-endpoint count = 5 -> regenerates ALL 3 to 5 each
        regen_res = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "target_url_ids": [target_id],
                "endpoint_keys": ["GET /health", "GET /items", "GET /stats"],
            },
            latest_user_message="重新生成接口测试用例，每个接口生成 5 条测试用例并测试",
        )
        assert regen_res["stage"] == "execution_completed", regen_res
        assert regen_res["verdict"] == "passed"
        assert regen_res["subagent"]["regenerated"] is True
        assert regen_res["cases_per_endpoint"] == 5

        async with app.state.database.session() as session:
            after_regen = list(
                (
                    await session.scalars(
                        select(ProjectCase).where(ProjectCase.project_id == project_id)
                    )
                ).all()
            )
        for ek in ("GET /health", "GET /items", "GET /stats"):
            ek_ids = {c.id for c in after_regen if c.endpoint_key == ek}
            assert len(ek_ids) == 5, f"{ek} expected 5 cases, got {len(ek_ids)}"
        assert health_ids_before.isdisjoint(
            {c.id for c in after_regen if c.endpoint_key == "GET /health"}
        )
        assert items_ids_before.isdisjoint(
            {c.id for c in after_regen if c.endpoint_key == "GET /items"}
        )
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_llm_case_generator_normalizes_non_strict_output_and_reaches_target_count(
    app, client
):
    """Verify LLM subagent accepts relaxed JSON specs (used_llm=True) and fills exact count."""
    spec_yaml = textwrap.dedent(
        """\
        openapi: 3.1.0
        info:
          title: LLM Normalizer Demo
          version: 1.0.0
        servers:
          - url: http://127.0.0.1:9999
        paths:
          /api/customer/list:
            get:
              summary: 客户分页
              parameters:
                - name: pageNum
                  in: query
                  schema: { type: integer, default: 1 }
              responses:
                '200':
                  description: ok
        """
    )
    commit = await client.post(
        "/api/projects/import/openapi/commit",
        json={"project_name": "LLMNormProject", "filename": "llm.yaml", "content": spec_yaml},
    )
    project_id = commit.json()["project"]["id"]
    cat = (await client.get(f"/api/projects/{project_id}/catalogs/latest")).json()
    ep = CatalogEndpoint.model_validate(cat["endpoints"][0])

    # Non-strict LLM response wrapped in markdown + object
    # with int query, status_code, and json_exists expected=true
    fake_llm_content = (
        "```json\n"
        + json.dumps(
            {
                "cases": [
                    {
                        "endpoint_key": ep.key,
                        "name": "分页正常查询",
                        "category": "functional",
                        "rationale": "正向分页",
                        "request_spec": {
                            "method": "GET",
                            "path": "/api/customer/list",
                            "params": {"pageNum": 2},
                            "assertions": [
                                {"type": "status_code", "value": "200", "description": "ok"},
                                {"kind": "json_exists", "field": "data.list", "expected": True},
                                {
                                    "kind": "content_type",
                                    "expected": "application/json; charset=utf-8",
                                },
                            ],
                        },
                    },
                    {
                        "endpoint_key": ep.key,
                        "name": "非法页码校验",
                        "category": "validation",
                        "rationale": "负数页码",
                        "request_spec": {
                            "method": "GET",
                            "path": "/api/customer/list",
                            "query": {"pageNum": -5},
                            "assertions": [
                                {"kind": "status", "expected": [400, 422]},
                            ],
                        },
                    },
                ]
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    assert len(_extract_json_array(fake_llm_content)) == 2
    norm0 = _normalize_llm_case_spec(
        _extract_json_array(fake_llm_content)[0]["request_spec"], ep, "functional"
    )
    assert norm0["query"] == {"pageNum": "2"}
    assert any(a["kind"] == "status" and a["expected"] == 200 for a in norm0["assertions"])
    assert any(
        a["kind"] == "json_exists" and a["pointer"] == "/data/list" and a["expected"] is None
        for a in norm0["assertions"]
    )

    class _FakeClient:
        is_configured = True

        async def chat_completion(self, _req):
            return SimpleNamespace(content=fake_llm_content)

    fake_agent = SimpleNamespace(client=_FakeClient())
    report = await run_case_generator_subagent(
        app.state.database,
        project_id=project_id,
        catalog_version=1,
        endpoints=[ep],
        categories=["functional", "validation", "exception"],
        applied_skills=[],
        generation_agent=fake_agent,  # type: ignore[arg-type]
        cases_per_endpoint=5,
        regenerate=True,
        replace_existing=True,
    )
    assert report["used_llm"] is True
    assert report["generated_case_count"] == 5
    assert report["ready_count_by_endpoint"][ep.key] == 5


@pytest.mark.asyncio
async def test_source_scan_crm_project_achieves_full_e2e_parity_with_openapi(app, client, tmp_path):
    """End-to-end: Import CRM via source_scan, verify auth/DTO/WS/SSE/ports,
    acquire runtime token, generate 5 cases per endpoint, and pass against mocks.
    """
    repo_dir = _write_synthetic_crm_repo(tmp_path / "CRM阶段2")
    local_headers = {"Host": "127.0.0.1:8010"}

    preview = await client.post(
        "/api/projects/import/source/preview",
        json={"directory": str(repo_dir), "enrich_with_agent": False},
        headers=local_headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["endpoint_count"] == 12
    assert pdata["pending_review_count"] == 12
    by_key = {ep["key"]: ep for ep in pdata["endpoints"]}
    assert "WEBSOCKET /api/ws/chat" in by_key
    assert by_key["POST /ask/stream"]["protocol"] == "sse"
    assert by_key["GET /api/chat/ask/stream"]["protocol"] == "sse"
    assert by_key["POST /ask"]["request_schema"]["required"] == ["question"]

    protected_keys = {
        "GET /api/customer/list",
        "GET /api/customer/{id}",
        "POST /api/customer",
        "PUT /api/customer/{id}",
        "DELETE /api/customer/{id}",
        "GET /api/chat/ask/stream",
    }
    for ek, ep in by_key.items():
        if ek in protected_keys:
            assert ep["auth_required"] is True, ek
            assert "token" in ep["auth_schemes"], ek
        else:
            assert ep["auth_required"] is False, ek

    # Docker-compose host ports discovered cleanly
    svc_map = {s["service_key"]: s for s in pdata["discovered_services"]}
    assert svc_map["crm-backend"]["targets"][0]["base_url"] == "http://127.0.0.1:8081"
    assert svc_map["crm-rag-fastapi"]["targets"][0]["base_url"] == "http://127.0.0.1:8002"

    # No SQL false positive on Javadoc, README, or frontend JS
    sql_rules = [f for f in pdata["security_findings"] if f["rule_id"] == "SEC-SQL-BINDING"]
    assert all(f["status"] == "verified" for f in sql_rules), sql_rules

    commit = await client.post(
        "/api/projects/import/source/commit",
        json={
            "project_name": "CRM源码端到端验收",
            "directory": str(repo_dir),
            "enrich_with_agent": False,
        },
        headers=local_headers,
    )
    assert commit.status_code == 201, commit.text
    project_id = commit.json()["project"]["id"]

    # Spin up live mock CRM Java + Python RAG backends and rebind targets
    java_server = await LocalServer(_build_mock_crm_java_app()).start()
    rag_server = await LocalServer(_build_mock_rag_app()).start()
    try:
        targets = (await client.get(f"/api/projects/{project_id}/targets")).json()
        java_target = next(t for t in targets if t["service_key"] == "crm-backend")
        rag_target = next(t for t in targets if t["service_key"] == "crm-rag-fastapi")

        for tgt, base_url in (
            (java_target, java_server.base_url),
            (rag_target, rag_server.base_url),
        ):
            upd = await client.patch(
                f"/api/projects/{project_id}/targets/{tgt['id']}",
                json={"base_url": base_url, "selected": True},
            )
            assert upd.status_code == 200

        # Step 0: Inspect test plan MUST detect token auth (no Bearer prefix) & login/register
        plan = await inspect_workbench_test_plan(
            app.state.database,
            {"project_id": project_id, "target_url_ids": [java_target["id"], rag_target["id"]]},
        )
        prereq = plan["prerequisite_analysis"]
        assert prereq["needs_prerequisite_auth"] is True
        assert prereq["credential_status"] == "needs_account_or_token"
        assert prereq["inferred_auth_header"] == "token"
        assert prereq["inferred_auth_prefix"] == ""
        assert set(prereq["dependent_endpoints"]) == protected_keys
        prereq_by_key = {p["endpoint_key"]: p for p in prereq["prerequisite_endpoints"]}
        assert {"POST /api/user/login", "POST /api/user/register"} <= set(prereq_by_key)
        assert prereq_by_key["POST /api/user/login"]["inferred_token_pointer"] == "/data/token"

        # Step 1: Save test account, enable writes, acquire runtime JWT via register + login
        saved = await save_project_test_account_tool(
            app.state.database,
            {
                "project_id": project_id,
                "identifier_field": "email",
                "identifier": "qa@example.com",
                "password": "QaPassword123",
                "token_header_name": "token",
                "token_prefix": "",
            },
        )
        assert saved["ok"] is True, saved

        writes = await set_project_allow_writes_tool(
            app.state.database,
            {"project_id": project_id, "allow_writes": True, "user_confirmed": True},
            latest_user_message="同意开启写入权限",
        )
        assert writes["ok"] is True, writes

        auth_res = await acquire_project_auth_token_tool(
            app.state.database,
            app.state.settings,
            {
                "project_id": project_id,
                "create_account_if_needed": True,
                "allow_full_catalog_scan": True,
            },
        )
        assert auth_res["ok"] is True, auth_res
        assert auth_res["header_name"] == "token"
        assert auth_res.get("token_prefix", "") == ""

        # Step 2: Execute ALL 12 endpoints with explicit 5 cases/endpoint -> 60 cases, 100% pass!
        run_res = await run_workbench_collaborative_test(
            app.state.acceptance_runs,
            app.state.database,
            {
                "project_id": project_id,
                "target_url_ids": [java_target["id"], rag_target["id"]],
            },
            latest_user_message="请重新生成接口测试用例并测试，每个接口生成 5 条测试用例",
        )
        assert run_res["stage"] == "execution_completed", run_res
        assert run_res["cases_per_endpoint"] == 5
        assert run_res["executed_case_count"] == 60
        assert run_res["failure_diagnostics"]["has_failures_or_skips"] is False, run_res[
            "failure_diagnostics"
        ]
        assert run_res["verdict"] == "passed"
    finally:
        await java_server.stop()
        await rag_server.stop()


def test_real_crm_stage2_directory_source_scan_if_present():
    """Verify an optional local CRM fixture directory extracts all 12 endpoints, auth, and ports."""
    raw_dir = os.environ.get("API_AGENT_CRM_FIXTURE_DIR", "").strip()
    if not raw_dir:
        pytest.skip("Set API_AGENT_CRM_FIXTURE_DIR to run local CRM fixture directory check")
    crm_dir = Path(raw_dir)
    if not crm_dir.is_dir():
        pytest.skip("Configured API_AGENT_CRM_FIXTURE_DIR does not exist")

    snapshot = scan_directory(crm_dir)
    endpoints, _warnings, findings = parse_source_snapshot_catalog(crm_dir.name, snapshot)
    services = discover_source_services(crm_dir.name, endpoints, snapshot=snapshot)

    assert len(endpoints) == 12
    by_key = {ep.key: ep for ep in endpoints}
    assert "WEBSOCKET /api/ws/chat" in by_key
    assert by_key["POST /ask/stream"].protocol == "sse"
    assert by_key["GET /api/chat/ask/stream"].protocol == "sse"
    assert by_key["GET /api/customer/list"].auth_required is True
    assert "token" in by_key["GET /api/customer/list"].auth_schemes
    assert by_key["POST /api/user/login"].auth_required is False
    assert by_key["GET /health"].auth_required is False

    # Optional WS token param must NOT have a dummy example that would trigger 401
    ws_token_param = next(
        (p for p in by_key["WEBSOCKET /api/ws/chat"].parameters if p.name == "token"), None
    )
    if ws_token_param is not None:
        assert ws_token_param.example is None

    svc_by_key = {s.service_key: s for s in services}
    assert svc_by_key["crm-backend"].targets[0].base_url == "http://127.0.0.1:8081"
    assert svc_by_key["crm-rag-fastapi"].targets[0].base_url == "http://127.0.0.1:8002"
    assert all(f.status == "verified" for f in findings if f.rule_id == "SEC-SQL-BINDING")

    for ep in endpoints:
        drafts = build_deterministic_drafts(
            ep, ["functional", "validation", "exception"], target_count=5
        )
        assert len(select_balanced_drafts(drafts, max_total=5)) == 5
