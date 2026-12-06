# 真实案例记录：利用 API-Agent 捕获 CRM Java 后端路径参数异常导致的内部类型泄露与 HTTP 200 误用

> **文档说明**：本文记录使用本仓库 **API-Agent** 对本地 Docker 部署的 CRM 系统开展自动化协同接口测试时，捕获并经实机复核定性的一起典型真实后端安全与异常处理缺陷案例。文中涉及的测试凭据与令牌均已脱敏，本地回环地址对应本仓库配套的 Docker CRM 测试栈（参见 [CRM 接口测试清单](CRM接口测试清单.md)）。

## 案例概览

| 项目 | 说明 |
| --- | --- |
| **被测系统** | 本地 Docker CRM Java 后端（Spring Boot 3 / Java 17，`crm-backend`） |
| **目标服务地址** | `http://127.0.0.1:8081`（本地 Docker 测试栈回环入口） |
| **受影响接口** | `GET /api/customer/{id}`、`PUT /api/customer/{id}`、`DELETE /api/customer/{id}` |
| **使用工具** | **API-Agent** 项目测试工作台（主/子 Agent 协同测试、参数边界变异生成与 `no_stacktrace_leak` 安全断言） |
| **核验记录** | 连续 3 轮工作台完整验收记录及针对 `http://127.0.0.1:8081` 的直接实机复现 |
| **表面现象** | 全量 12 个接口测试中，其余用例全部通过，唯独 `/api/customer/{id}` 相关的 **5 条参数边界用例持续失败**，容易被误以为是“测试断言写得太严” |
| **审核定性** | **100% 并非断言误判，而是 CRM 后端真实安全与异常处理缺陷**：命中 **CWE-209（敏感错误信息泄露）** / **OWASP API8:2023（安全错误配置）**，同时存在 **HTTP 200 掩盖异常** 的状态码误用 |

---

## 一、问题背景

在工作台对 CRM 系统（Java 业务后端 + Python RAG 服务，共 12 个接口）执行全量协同测试后，测试结果中几乎所有功能、鉴权与边界用例均顺利通过，唯独 `GET /api/customer/{id}`、`PUT /api/customer/{id}`、`DELETE /api/customer/{id}` 三个接口的 **5 条路径参数边界用例** 反复报红。

由于接口实际返回了 `HTTP 200`，且 `content_type = application/json` 断言也已通过，乍看之下很容易产生疑问：

> “这些失败到底是 API-Agent 的断言规则误判，还是 CRM 系统本身存在安全/异常处理漏洞？”

为了给出确凿结论，我们对连续 3 轮完整工作台验收记录进行了全量失败证据审计，并直接向运行中的 `http://127.0.0.1:8081` 发起实机复现验证。

---

## 二、API-Agent 实测发现与复现证据

### 1. 实测触发与诊断链路

```mermaid
sequenceDiagram
    participant U as 测试人员
    participant A as "API-Agent (主/子 Agent)"
    participant C as "CRM Java 后端 (127.0.0.1:8081)"

    U->>A: 勾选 CRM 接口发起主/子 Agent 协同测试
    A->>C: 前置登录 POST /api/user/login 获取运行时 Token
    C-->>A: 返回 HTTP 200 + data.token
    A->>A: 子 Agent 按路径参数整型约束生成边界变异输入 (not_an_integer / 1.5)
    A->>C: 携带有效 token 请求 GET/PUT/DELETE /api/customer/1.5 (及 /not_an_integer)
    C->>C: Spring MVC 将路径参数转换为 java.lang.Long 抛出 MethodArgumentTypeMismatchException
    C-->>A: 返回 HTTP 200，响应体 code="500" 且 msg 暴露原始异常文本
    A->>A: no_stacktrace_leak 断言命中 java_internal_type_leak -> 判定失败
    A-->>U: 主 Agent 判定为「真实后端缺陷」，停止无效重试并输出证据与修复建议
```

### 2. 受影响接口与失败用例分布

核查连续 3 轮 CRM 验收运行记录，每一轮全部 5 条失败用例的失败原因 **100% 一致**，均命中 `no_stacktrace_leak`（`java_internal_type_leak`）：

| 受影响接口 | 触发变异输入（路径参数 `id`） | 实际 HTTP 状态 | 失败断言类型 | 实际命中特征 |
| --- | --- | --- | --- | --- |
| `GET /api/customer/{id}` | `/api/customer/not_an_integer` | `HTTP 200` | `no_stacktrace_leak` | `java_internal_type_leak` |
| `GET /api/customer/{id}` | `/api/customer/1.5` | `HTTP 200` | `no_stacktrace_leak` | `java_internal_type_leak` |
| `PUT /api/customer/{id}` | `/api/customer/not_an_integer` / `1.5` | `HTTP 200` | `no_stacktrace_leak` | `java_internal_type_leak` |
| `DELETE /api/customer/{id}` | `/api/customer/not_an_integer` / `1.5` | `HTTP 200` | `no_stacktrace_leak` | `java_internal_type_leak` |

### 3. 实机复现原始响应证据

携带有效运行时鉴权头（`token: <JWT_PLACEHOLDER>`）直接向本地运行中的 `http://127.0.0.1:8081` 发送 `DELETE /api/customer/1.5` 或 `GET /api/customer/1.5`，CRM Java 后端稳定返回如下结果：

- **实际 HTTP 状态码**：`200 OK`
- **实际响应体**：

```json
{
  "code": "500",
  "msg": "Method parameter 'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"1.5\"",
  "data": null
}
```

### 4. 为什么人工前端自测漏检，而 API-Agent 一测即暴露？

| 对比维度 | 常规前端页面手工测试 | API-Agent 自动化协议与边界测试 |
| --- | --- | --- |
| **输入覆盖** | 前端列表点击详情/编辑/删除时，只会传递数据库返回的合法整型 `id` | 自动读取 OpenAPI `path` 参数的 `integer` 类型约束，生成 `not_an_integer`、`1.5` 等边界变异输入 |
| **响应审查** | 通常仅关注页面是否崩溃或状态码是否为 `200` | 默认对所有响应体执行 `no_stacktrace_leak` 扫描，精准识别 Java/SQL/框架内部类型泄露特征 |
| **重试策略** | 容易误当作偶发错误或放宽断言放行 | 主 Agent 识别 `backend_security_or_error_leak` 后立即判定为真实后端缺陷并停止重试，禁止用修改断言来掩盖漏洞 |

---

## 三、定性分析：为什么确认不是断言问题？

从以下三个独立维度可以 100% 排除“API-Agent 断言误报”的可能：

1. **测试输入完全正当**：路径参数 `id` 在接口契约中定义为整型，外部攻击者、异常客户端或第三方集成完全可能传入字符串或小数；后端接口必须具备对非法路径参数的防御性校验能力。
2. **响应体确凿泄露了内部实现细节**：响应 JSON 的 `msg` 字段直接输出了 Spring MVC `MethodArgumentTypeMismatchException.getMessage()` 的原始异常文本，明文暴露了：
   - 服务端语言与运行时类型体系（`java.lang.String`、`java.lang.Long`）；
   - 后端 Controller 方法参数名（`Method parameter 'id'`）与 Spring 参数绑定转换机制。
   这直接符合 **CWE-209（Generation of Error Message Containing Sensitive Information）** 与 **OWASP API8:2023（Security Misconfiguration）** 定义的信息泄露特征。
3. **HTTP 状态码语义错误**：客户端传入格式非法的路径参数属于典型的 `4xx` 客户端请求错误，却返回了 **`HTTP 200` + 业务码 `"500"`**。这不仅把客户端参数错误误归类为服务端内部故障，还会误导 API 网关、反向代理、APM 监控与调用方 SDK 将异常请求误判为成功响应。

---

## 四、根因深度剖析

结合实测响应文本，CRM Java 后端的问题位于全局异常处理器（`@RestControllerAdvice`）的兜底捕获逻辑：

- 当路径参数 `/api/customer/1.5` 无法转换为 Controller 方法声明的 `Long id` 时，Spring MVC 在进入业务方法前抛出 `MethodArgumentTypeMismatchException`；
- 后端未针对参数类型转换异常编写专门的 `@ExceptionHandler`，导致该异常落入通用兜底 `Exception` 处理器；
- 兜底处理器直接将 `e.getMessage()` 拼入统一返回结构 `Result.error("500", e.getMessage())`，并以默认 `HTTP 200` 直接返回给客户端。

```mermaid
flowchart LR
    subgraph Bad["当前缺陷链路 (HTTP 200 + 内部类型泄露)"]
        direction TB
        B1["非法路径参数 /api/customer/1.5"] --> B2["Spring 抛出 MethodArgumentTypeMismatchException"]
        B2 --> B3["落入兜底 Exception 处理器"]
        B3 --> B4["直接返回 e.getMessage() 且 HTTP 状态为 200"]
        B4 --> B5["泄露 java.lang.String / java.lang.Long 等内部细节"]
    end

    subgraph Good["规范修复链路 (HTTP 400 + 脱敏提示)"]
        direction TB
        G1["非法路径参数 /api/customer/1.5"] --> G2["Spring 抛出 MethodArgumentTypeMismatchException"]
        G2 --> G3["命中专用参数异常处理器"]
        G3 --> G4["服务端日志记录完整异常详情"]
        G3 --> G5["对外返回 HTTP 400 + 通用提示「参数格式不正确」"]
    end
```

---

## 五、CRM Java Spring 后端修复方案

建议在 CRM Java 后端的全局异常处理器中显式拦截参数绑定/校验类异常，并将内部异常详情**仅输出到服务端日志**，对外返回规范 HTTP 状态码与通用中文提示：

```java
@Slf4j
@RestControllerAdvice
public class GlobalExceptionHandler {

    /** 拦截路径/查询参数类型转换失败（如 Long id 收到 "1.5" 或 "not_an_integer"） */
    @ExceptionHandler(MethodArgumentTypeMismatchException.class)
    public ResponseEntity<Result<Void>> handleTypeMismatch(MethodArgumentTypeMismatchException ex) {
        log.warn("Invalid parameter '{}' with value '{}': {}", ex.getName(), ex.getValue(), ex.getMessage());
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(Result.error("400", "请求参数格式不正确"));
    }

    /** 拦截请求体 JSON 解析失败或字段类型不匹配 */
    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<Result<Void>> handleUnreadable(HttpMessageNotReadableException ex) {
        log.warn("Malformed request body: {}", ex.getMessage());
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(Result.error("400", "请求体格式不正确"));
    }

    /** 拦截 @Valid / @Validated 参数校验失败 */
    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<Result<Void>> handleValidation(MethodArgumentNotValidException ex) {
        log.warn("Validation failed: {}", ex.getMessage());
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(Result.error("400", "请求参数校验未通过"));
    }

    /** 兜底未知异常：严禁把 ex.getMessage() 或堆栈原文直接返回给客户端 */
    @ExceptionHandler(Exception.class)
    public ResponseEntity<Result<Void>> handleUnexpected(Exception ex) {
        log.error("Unhandled server exception", ex);
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .body(Result.error("500", "服务内部异常，请稍后重试"));
    }
}
```

### 配套工程规范建议

1. **禁止响应体透传 `e.getMessage()`**：所有面向外部的错误响应只返回预定义错误码与用户可读文案，堆栈、类名、SQL 语句、字段绑定细节只进服务端日志或追踪系统。
2. **区分 HTTP 状态码与业务码**：参数类型错误统一返回 `HTTP 400`；未登录返回 `HTTP 401`；无权限返回 `HTTP 403`；未捕获服务端异常返回 `HTTP 500`，避免一律 `HTTP 200`。
3. **补充接口级状态码契约断言**：修复完成后，可在 API-Agent 对应边界用例中补充 `status_code = 400` 断言，确保后续迭代既防信息泄露、也防状态码回退为 `200`。

---

## 六、修复后使用 API-Agent 闭环回归验证

CRM 后端完成全局异常处理修复并重新部署后，可在 **API-Agent** 按以下步骤完成快速回归：

1. **单接口快速复测（`/request` 或工作台点击「单独测试」）**
   - 直接在工作台失败的 `/api/customer/{id}` 用例行点击 **「单独测试」**（工作台会自动注入当前项目的运行时 `token` 头，避免误报 `401`）；
   - 发送 `GET /api/customer/1.5` 与 `DELETE /api/customer/not_an_integer`，确认返回 `HTTP 400` 且响应体 `msg` 为脱敏通用提示，不含任何 `java.lang.*` 或异常类名。
2. **工作台定向回归（`/workbench`）**
   - 仅勾选受影响的 3 个接口（`GET /api/customer/{id}`、`PUT /api/customer/{id}`、`DELETE /api/customer/{id}`），点击 Agent 发起定向回归；
   - 确认 5 条原失败用例全部转为通过，整轮通过率达到 100%，且 `no_stacktrace_leak` 断言零告警。

---

## 七、案例总结

这次针对 CRM 系统的真实审计体现了 **API-Agent** 在发现深层后端质量与安全隐患方面的三项实战价值：

1. **契约驱动的自动化边界变异**：无需人工逐个构造畸形路径参数，系统自动依据 OpenAPI 整型约束生成 `not_an_integer`、`1.5` 等用例，精准击中前端页面不会触发的后端脆弱点。
2. **内置安全泄露检测穿透「HTTP 200 假象」**：即便后端以 `HTTP 200` 包装了报错响应，内置的 `no_stacktrace_leak`（含 `java_internal_type_leak`）断言仍能第一时间揪出框架异常信息泄露。
3. **主 Agent 失败性质分流杜绝“为了通过而改断言”**：主 Agent 将 `no_stacktrace_leak` 自动归类为真实后端安全/异常处理缺陷而非可重试用例错误，避免盲目重试或放宽断言掩盖问题，直接产出可定位、可复现、可修复的工程证据。
