"""模型测试配置错误定义与目标地址/同源密钥解析器。

职责边界：
- 脱离 FastAPI Request/ApiError，统一执行 Base URL 规范化与同源已保存密钥复用策略；
- 跨源请求绝不复用已保存密钥，无可用密钥时返回空字符串。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from api_agent.infrastructure.config import Settings
from api_agent.llm.service import LLMSettingService, same_origin
from api_agent.llm.testing.protocol import normalize_base_url

__all__ = [
    "ModelTestRunActiveError",
    "ModelTestingConfigError",
    "resolve_testing_credentials",
]


class ModelTestingConfigError(ValueError):
    """模型测试参数、目标地址或并发容量不满足运行条件时抛出的领域错误。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ModelTestRunActiveError(RuntimeError):
    """尝试删除仍在排队或运行中的模型测试任务时抛出。"""


async def resolve_testing_credentials(
    session: AsyncSession,
    settings: Settings,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    use_saved_key: bool = False,
) -> tuple[str, str, bool, bool]:
    """解析模型测试服务的目标地址与临时密钥，严格阻止跨源复用已保存密钥。

    返回 ``(resolved_base_url, resolved_api_key, used_saved_key, has_custom_api_key)``；
    无可用密钥时 ``resolved_api_key`` 为空字符串 ``""``。
    """
    service = LLMSettingService(session, settings)
    saved = await service.get_client()

    raw_url = base_url.strip() if isinstance(base_url, str) else ""
    target_url = normalize_base_url(raw_url) if raw_url else normalize_base_url(saved.base_url)
    if not target_url:
        raise ModelTestingConfigError("invalid_base_url", "请填写合法的 http(s) Base URL")

    custom_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else ""
    if custom_key:
        return target_url, custom_key, False, True

    saved_key = (
        saved.api_key.strip() if isinstance(saved.api_key, str) and saved.api_key.strip() else ""
    )
    if use_saved_key and saved_key and same_origin(target_url, saved.base_url):
        return target_url, saved_key, True, False

    return target_url, "", False, False
