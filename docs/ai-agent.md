# AI 编排与智能测试使用说明

2026-12-17：全站测试工作台已收敛为「**项目中心首页（`/` → `/projects`）+ 多 URL 项目工作台（`/workbench`、`/projects/:projectId`）+ 单点接口测试（`/request`）+ 实时测试（`/long-connection`）+ 大模型测试（`/model-testing`）+ 执行结果汇总（`/history`）**」（已移除旧版「智能群测」`/testcases` 页面与 `tasks/` 后端模块，有用工具已迁入 `projects/local_browser.py`、`projects/openapi_utils.py` 与 `assistant/chat_helpers.py`）。所有测试页均接入基于 **LangGraph `StateGraph`**（`assistant/graph.py`）编排的页面级隔离 **Agent 智能助手**（`/api/assistant/*`，支持 `console` / `websocket` / `model_testing` / `workbench` 4 个规范作用域，输入框默认固定在底部）、**全局唯一用户偏好记忆**（`/api/memories*`，全测试页共享，用户在对话中表达「我想要你…」「我喜欢…」时由 Agent 自动调用 `save_user_memory` 记录并可在「系统设置 → 模型与知识」查看修改）与后台持久化运行器；全站 4 页统一支持刷新页面不丢待回用户消息、**5 轮对话自动截断**（发送新消息后达到 5 轮即清空旧缓存并仅保留前一轮对话，右下角提示「已压缩当前对话记录」）、发送消息与刷新页面自动滚到底部、每条 AI 回复底部迷你复制按钮、三点上下跳动加载动效、跨页统一的精炼不重复总结与实时快照同步、冷却间隔（`cooldown_ms`，默认 `500 ms`）、单条带 `AI 测试` 标注的历史聚合、可点击 `CaseLinkBlock` 子用例只读回放、切页后台保活与自动重连、原子对话分叉以及向量知识库检索（`/api/knowledge/*`）。项目工作台采用 **主 Agent + 子 Agent 协同测试闭环**：由单个可编辑快捷按钮「测试选中接口」填入输入框，支持主 Agent 通过 `update_workbench_selection` 同步更新前端勾选 UI、两标签页「测试账号 + 基础环境」配置与本机同源「单独测试」自动鉴权（`POST /api/projects/{id}/solo-test-auth`）、逐接口实时流式用例生成与执行推送（`endpoint_progress` / `workbench_case_result`）、**失败子集复测原地合并回主运行**（`merge_retry_run_into_parent` + `run_updated`，保留未复测接口状态与真实缺陷裁定、不分裂线程），以及点击「清空」或重新开始测试时同步清空对应接口用例与底部统计图表。既有基于 LangGraph 的 `/api/agent/runs` 多轮补测闭环继续兼容保留。大模型服务默认开启（`LLM_MODE=openai`、`enabled=true`），支持按用途分别配置「Agent 对话模型」与可选「接口文档与 test 生成模型」。

## 五条常用路径怎么选

| 场景 | 用哪个页面 / 接口 | 说明 |
| --- | --- | --- |
| 多服务 / 多 URL 项目级接口导入、用例与主/子 Agent 协同验收 | `/projects` → `/projects/:projectId`（`/workbench`） | 支持 OpenAPI / 本机源码扫描导入、项目级持久化的目标 URL/接口勾选与「允许写入」、单生效系统/项目 Skill、主/子 Agent 协同规划/鉴权协商/生成/执行/失败诊断重试闭环，以及接口行内单槽位慵懒 SVG 实时进度与「通过 X/Y」结果展示 |
| 测单条 HTTP / SSE 接口或让 Agent 发起多轮单接口测试 | `/request` 接口测试 | 支持实时 NDJSON SSE 观察、后台运行不断连、Agent 工具调用（`console` 作用域）与多轮子用例只读回放 |
| 调试 WebSocket 双向消息或让 Agent 运行多轮 WS 套件 | `/long-connection` 实时测试 | 仅 WebSocket：双向收发、关闭码、事件回放、Agent 工具调用（`websocket` 作用域）与持久化断言判定 |
| 探测外部大模型供应商接口能力与模态 | `/model-testing` 大模型测试 | 支持多协议探测（流式 TTFT、工具调用、结构化输出、输入/输出模态）、持久化历史（绝不落库明文 `api_key`）、Agent 工具调用（`model_testing` 作用域） |
| 使用原多轮 AI 补测闭环 | `/api/agent/runs` | 仍独立可用，适用于基于契约的生成 → 执行 → 诊断 → 单因素补测闭环 |

## 页面级 Agent 工具测试架构（`/api/assistant/*`）

工作台与各测试页的 `Agent` 助手统一接入 `AssistantRunManager` 与 `AssistantToolRegistry`，具备以下安全与交互约束：

1. **严格页面作用域隔离 + LangGraph 编排 + 全局记忆统一接入**：分别绑定 `scope = "console" | "websocket" | "model_testing" | "workbench"`，通过 `assistant/graph.py` 中的 LangGraph `StateGraph` 驱动 `llm_turn -> execute_tools -> summarize_after_limit` 多跳调度，每个作用域仅能调用自身白名单内的测试工具、只读知识库查询及全站统一的 `save_user_memory` / `delete_user_memory` 全局记忆工具，禁止跨页调用其他工作台工具。
2. **后台多跳运行、刷新不丢消息与无损重连**：`POST /api/assistant/runs` 返回 `202` 与 `Location`，并记录 `pending_user_message` 及首帧 `user_message`；前端通过 `GET /api/assistant/runs/{run_id}/live` 订阅 NDJSON 帧（含 `endpoint_progress`、`form_patch`、`context_compressed`）。切换页面或刷新时客户端断流**绝不取消**后台测试，返回后立即恢复正在处理的提问并自动续播，仅显式点击停止才调用 `POST /api/assistant/runs/{run_id}/cancel`。
3. **5 轮对话自动截断（全站统一）**：按「用户发出 + AI 回复 = 1 轮」计数，发送新消息后上下文达到 **5 轮**（`COMPRESS_TRIGGER_ROUNDS = 5`）即立即清空旧对话缓存，仅保留发送前 **1 轮（2 条消息）**（`COMPRESS_KEEP_PRIOR_ROUNDS = 1`），并推送 `context_compressed` 帧在页面右下角弹出提示。
4. **主/子 Agent 协同测试闭环（`workbench` 作用域）**：工作台提供 `inspect_workbench_test_plan`、`update_workbench_selection`（同步前端目标 URL / 接口勾选 UI）、`set_project_allow_writes`、`save_project_test_account`、`acquire_project_auth_token`、`run_workbench_collaborative_test` 与 `retry_failed_workbench_endpoints`。主 Agent 先全局分析鉴权与写接口依赖：需要 JWT 时通过前置鉴权子 Agent 登录或注册取 Token，运行期 JWT 仅存内存并通过受控 `AuthReference` 注入执行引擎（不落明文到数据库与日志）；更改项目级「允许写入」必须获得用户明确同意（防常见词误触发）；子 Agent 逐接口实时推送 `endpoint_progress` 与 `workbench_case_result` 帧；单轮失败后主 Agent 先分析根因（区分真实后端安全/异常泄露缺陷 vs 鉴权/断言问题）并指导子 Agent 避重重生成重试，失败子集签名未变时停止循环并输出精炼不重复总结（可附 1 个合法 Mermaid 图表）。
5. **冷却间隔、单条标注历史、只读回放与原子分叉**：单接口/长连接多轮 AI 测试遵守设置页 `cooldown_ms`（默认 `500 ms`），整场测试聚合为单条带 `AI 测试` 徽标的历史；回复中内嵌可点击的 `CaseLinkBlock` 实现子用例只读回放，从已有历史发起新测试时服务端原子分叉出新线程不污染旧记录。
6. **零明文密钥与向量知识库**：大模型测试仅在请求内存中使用临时凭据（`ephemeral_api_key`），数据库与助手消息均自动脱敏、不落库明文 `api_key`；Agent 可通过 `/api/knowledge/*` 检索项目功能与使用指南知识库（已构建向量索引时走向量检索，未构建时自动词法回退）。

## 开始使用

1. 按根 README 启动后端（端口 `8010`）。大模型服务默认开启；在「系统设置」页填写 OpenAI 兼容服务的 `Base URL`、模型名及所需密钥后保存即可生效。数据库配置优先于环境配置；只有未创建数据库配置记录时才回落到环境配置，已保存但显式停用的配置不会被环境变量覆盖。
   - **双模型分工**：「Agent 对话模型」（`model`）用于 AI 对话、工具调度与 AI 总结，并可在 Agent 输入框右侧经 `PATCH /api/settings/llm/model` 快捷切换；「接口文档与 test 生成模型」（`generation_model`）默认跟随 Agent，开启「自定义模型」后可独立指定。
2. 如需限制可测目标范围，可将目标 origin 加入 `TARGET_ALLOWED_ORIGINS`（留空 `[]` 表示允许任意合法目标地址，可按需配置显式白名单）；模型服务的远端 Base URL 与被测 origin 是两个不同概念。
3. 推荐直接在项目工作台（`/workbench` / `/projects/:projectId`）导入 OpenAPI / Swagger 文档（`.json` / `.yaml` / `.yml` / 文本，上限 512 KiB）或使用「生成接口文档」通过本机目录选择器临时扫描源码。目标 URL 与勾选范围、项目级「允许写入」权限及测试账号均按项目持久化（写请求默认关闭，需手动勾选或在对话中明确同意由 Agent 调用 `set_project_allow_writes` 开启）。
4. 三个单点/长连接/大模型测试页底部及项目工作台右侧均提供 **Agent** 助手（输入框默认固定在底部，持久化线程 `/api/assistant/threads/{scope}/{history_id}`），支持 `Enter` 直接发送、`Shift + Enter` 换行（输入法组合态不误触）；发送前若输出区停留在最后一行（或尚无输出），后续流式输出自动跟进到底部，若用户主动向上翻看则停止拉回。

有效模型配置可通过 `/api/llm/status` 核验，数据库配置优先于环境配置。文档识别的输出预算为 16,000 token，其他结构化调用从 6,000 token 开始。模型以 `length` 结束时，下次修复调用将输出预算翻倍，最高 32,000 token，仍计入原有调用次数和时间限制。推理模型的思考 token 也可能占用该预算。

SSE 用例支持 GET，以及携带 JSON 请求体的 POST 等 HTTP 请求方式。POST SSE 仍受任务的写请求许可开关控制。GET、HEAD、OPTIONS 用例不能携带请求体。多目标文档需要按 origin 分别创建任务，目标鉴权凭据由本地执行者补充。

目标地址受 `TARGET_ALLOWED_ORIGINS` 控制（留空 `[]` 表示允许任意合法 HTTP/HTTPS/WS 目标；配置非空列表时仅放行白名单 origin，且屏蔽云元数据网段）。路径必须是文档中的相对路径；拒绝绝对 URL 和网络路径引用。标准文档生成器基于操作定义、参数样例与成功状态基线生成用例，并保留 `x-test-cases` 与扩展测试用例；没有样例语义时不伪造业务预期。外部 `$ref` 解析未实现，内部循环 `$ref` 会安全截断并在报告中提示限制。

示例见 `examples/agent/register-run.json`。示例假设自己在 9100 端口提供了 `/register`，不会启动或更改实际业务系统。

```powershell
$run = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8010/api/agent/runs' `
  -ContentType 'application/json' -InFile 'examples/agent/register-run.json'
Invoke-RestMethod -Uri "http://127.0.0.1:8010/api/agent/runs/$($run.id)"
Invoke-WebRequest -Uri "http://127.0.0.1:8010/api/agent/runs/$($run.id)/report" `
  -OutFile 'agent-report.md'
```

创建返回 `202` 和 `Location`；任务由应用持有，与创建它的 HTTP 请求无关。读取详情轮询 `status`；终态包括 `completed/error/timed_out/cancelled/interrupted`。`completed` 表示编排结束，可以包含失败断言，不表示目标没有问题。

## 四项能力的接口

| 操作 | 接口 | 结果 |
| --- | --- | --- |
| 契约生成 | `POST /api/agent/generate` | `{plan, intents, notes}`；`plan` 可直接传给现有 `validate_plan`、`run_plan` 或 `/api/executions` |
| 根因诊断 | `POST /api/agent/diagnose` | 输入 `{contract, plan, result, round_index?}`，输出确定性 `evidence` 与 AI `analysis` |
| 自适应决策 | `POST /api/agent/adapt` | 输入 `{contract, plan, diagnosis, remaining_requests, previous_requests?, allow_mutating_followups?, round_index?}`，输出继续标志、下一轮计划、变异说明及拒绝原因 |
| 完整闭环 | `POST /api/agent/runs` | 在同一预算内生成 → 执行 → 断言 → 诊断 → 补测 → 报告概述 |
| 详情与报告 | `GET /api/agent/runs/{id}`、`GET /api/agent/runs/{id}/report` | 完整脱敏证据 JSON 和 Markdown；运行中或异常结束也可读取部分报告 |
| 取消 | `POST /api/agent/runs/{id}/cancel` | 等待在途执行收尾并保存部分报告，不开始后续补测 |

生成接口和闭环中的 `max_cases` 默认 8，范围 1–50。每个生成/诊断/决策输出最多一次格式修复，修复计模型预算。独立能力接口每次最多两次模型调用，且不会执行目标请求；完整闭环共享全程预算。

## 模型与代码各自负责什么

模型负责理解字段含义、提出有价值的用例、解释差异及选择补测维度。模型输出是受限 JSON 数据，不执行模型给出的工具、代码或脚本。生成的每条用例都有 category、rationale 和 basis；`basis=contract` 需逐字引用契约，`inferred` 表示期望来自推断，需要人工核对。逐字引用存在只证明来源文本存在，不是语义证明。

代码固定执行 origin、方法、路径模板、凭据引用及预算；生成的请求还必须经过 `ExecutionService.parse`。诊断中 `r0:case-id:a0` 表示第 0 轮、指定用例、第 0 条断言；引用不存在的证据会被拒绝。根因始终作为假设展示，报告的“已证实”仅指实际 HTTP/断言观察，不把模型期望差异直接升级为已确认业务缺陷。

补测使用 `parent_id + hypothesis_id + location + pointer + value`，代码从父用例复制并修改一个 body/query 标量或一个路径段，模型另给出期望断言。禁止把一整个对象或数组替换作为“单因素”；支持删除单个标量必填字段。HTTP 请求语义相同而只有 ID/断言不同的候选也会去重。修改类操作默认不补测；`allow_mutating_followups=true` 表示显式允许本次运行自动再次发送 POST/PUT/PATCH/DELETE，操作者应只在可重置或无状态目标使用。当前不实现多步数据清理、事务回滚和数据库验收。

现有 `ExecutionPlan.auth_ref` 作用于整份计划，带 token 与不带 token 的用例需分开生成/执行；不会让模型在请求中直接填 Authorization。公开注册接口未声明鉴权时不会强制要求生成 401。

## 预算、持久化与退化

默认 `limits`：`target_requests=16`、`model_calls=8`、`max_rounds=3`、`wall_time_seconds=120`；上限分别为 100、30、10、600。应用最多同时运行 4 个 AI 任务，超过返回 429。

每次模型调用、每轮 HTTP 派发前均把预留写入本地 JSON，再发送请求。HTTP 预算保守按整轮计划占用，实际观察到的尝试数与未知数另外报告；不能将消耗上界说成真实发包数。模型失败也占用一次调用，不隐式重试网络请求。报告概述本身消耗模型预算；余额不足时仍能生成确定性 Markdown 报告。

达到请求/轮次/时间上限、没有有效补测、没有假设或连续两轮未发现新断言/状态异常特征时停止。模型超时、鉴权失败、输出拒绝和预算不足明确记录，已有 HTTP/断言证据保留；模型失败不会把未知结果变成通过。

记录保存在 `ARTIFACT_DIR/agent/{UUID}.json`，以临时文件 + 原子替换保存。输入快照先脱敏再计算 SHA-256，之后不再修改；每轮执行计划追加保存。应用重启将 queued/running 记录标记为 interrupted，在途额度保守计消耗/未知，不自动重发。

模型上下文与记录按已知凭据、敏感字段、手机号/邮箱规则脱敏；密码/token 属性的 schema 约束保留，秘密 example/default/enum 等值遮蔽。目标响应正文/头不发给模型、不写入 AI 证据文件；诊断使用状态、错误类别和已脱敏断言差异。脱敏不是任意个人数据识别器，不应提交含无关私人数据的契约。快照含脱敏值，不是可直接重放的原始请求副本。

## 验证入口与当前边界

```powershell
# 不使用外部供应商的回归测试（含 LangGraph 状态图与工作台复测原地合并）
Set-Location backend
& .venv/Scripts/python.exe -m pytest tests/agent tests/acceptance/test_langgraph_retry_merge.py -q
```

紧凑侧边栏（`58px`，图标气泡仅在鼠标悬浮时显示）提供顶部 Logo（首页 `/projects`）、「工作台」（`/workbench` / `/projects/:projectId`）、「接口测试」（`/request`）、「实时测试」（`/long-connection`）、「大模型测试」（`/model-testing`）、「执行结果」（`/history`，汇总 HTTP 请求、长连接会话、项目列表与大模型测试四类页签）和「系统设置」（`/settings`，分「模型与知识」「测试与引擎」「外观与交互」「系统与会话」四标签页）；实时测试仅负责 WebSocket 调试，SSE 由接口测试或项目工作台执行。

项目验收工作台（`/api/projects/*` + `/api/acceptance-runs/*`）与 `/api/agent/runs` 多轮 AI 闭环各自保持清晰边界：上传 API 文档后，标准 OpenAPI/Swagger JSON/YAML 由本地识别，非标准 UTF-8 文本交由已配置模型结构化识别；内置生成器支持路径/查询/请求体参数边界与受控多步骤变量依赖链（`variables` / `extract` / `depends_on` / `always_run`），按序复用 HTTP/SSE 与 WebSocket 执行能力，并支持只读 SQLite 校验（需显式配置 `ACCEPTANCE_ALLOWED_SQLITE_DIRS` 白名单目录）。当前不集成 Schemathesis/RESTler。前端图标统一使用本地打包的 `lucide-vue-next`（已移除 `@iconify/*` 依赖），不依赖运行时远端服务。

模型客户端的 HTTP 传输和响应解析分别由 `llm/client.py`、`llm/response.py` 负责。畸形结构、非法 Unicode 或工具参数中的非有限数字会转为 `LLMResponseError`，`/api/llm/chat` 返回 502；错误文本不包含供应方原始响应。填写完整 `/chat/completions` 地址也可正确查询同一服务的 `/models`。
