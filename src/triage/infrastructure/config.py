"""Настройки сервиса из окружения и `.env` (префикс `TRIAGE_`)."""

from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    Field,
    Secret,
    StringConstraints,
    field_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from triage.domain.models import TriagerKind
from triage.infrastructure.auth import ApiKey


def _without_credentials(url: AnyHttpUrl) -> AnyHttpUrl:
    """Ключ задаётся только через `llm_api_key`: кредлы в URL видны в repr настроек."""
    if url.username or url.password:
        raise ValueError("credentials in URL are not allowed, use TRIAGE_LLM_API_KEY")
    return url


def _without_embedding_credentials(url: AnyHttpUrl) -> AnyHttpUrl:
    """Эмбеддинги вызываются без ключа (спека 06, раздел 7); кредлы в URL видны в repr настроек."""
    if url.username or url.password:
        raise ValueError("credentials in URL are not allowed: embeddings are called without a key")
    return url


def _without_query(url: AnyHttpUrl) -> AnyHttpUrl:
    """SDK дописывает путь после query: `…/v1?a=1` → `…/v1/?a=1chat/completions`.

    Fragment на сервер не уходит, но `httpx2` печатает его в лог вместе с URL.
    Пустые `?` и `#` тоже: у них query / fragment — `""`, а не `None`.
    """
    if url.query is not None or url.fragment is not None:
        raise ValueError("query and fragment in URL are not allowed: the SDK breaks the path after a query, a fragment is never sent")
    return url


class Settings(BaseSettings):
    # hide_input_in_errors: ошибка валидации не повторяет входное значение — ключ
    # не попадёт в текст исключения и в лог при старте (LLM02). Только str / repr:
    # errors() и json() ошибки вход несут, как и причина SettingsError при битом JSON — их не логировать.
    model_config = SettingsConfigDict(
        env_prefix="TRIAGE_", env_file=".env", hide_input_in_errors=True
    )

    app_name: str = "ai-incident-triage"
    env: str = "dev"
    # Как у uvicorn --log-level: только нижний регистр; уровень логгера `triage` (main.app_from_env).
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    triager: TriagerKind = TriagerKind.HEURISTIC
    llm_base_url: Annotated[
        AnyHttpUrl, AfterValidator(_without_credentials), AfterValidator(_without_query)
    ] = AnyHttpUrl(
        "http://localhost:11434/v1"
    )
    # Не от `llm_base_url`: облачный чат работает с локальными эмбеддингами.
    embedding_base_url: Annotated[
        AnyHttpUrl, AfterValidator(_without_embedding_credentials), AfterValidator(_without_query)
    ] = AnyHttpUrl("http://localhost:11434/v1")
    # Каталог индексов, а не корпуса. Строка, а не Path: пустое значение стало бы текущим каталогом.
    knowledge_dir: str | None = Field(default=None, min_length=1)
    llm_model: str = Field(default="qwen3:8b", min_length=1)
    # inf отменил бы защиту от зависшей модели.
    llm_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    # LLM10: потолок — чтобы опечатка не сняла лимит.
    llm_max_tokens: int = Field(default=1000, ge=1, le=8192)
    llm_reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    # Ключ LLM-провайдера; Ollama он не нужен. Печатаемый ASCII без пробелов: иначе
    # ключ ушёл бы в Authorization с пробелами или упал UnicodeEncodeError на каждом
    # вызове. Secret маскирует его в repr и str; к SecretStr pattern не применяется.
    llm_api_key: Secret[Annotated[str, StringConstraints(pattern=r"^[!-~]+$")]] | None = None
    # Ключи клиентов: тенант и SHA-256 ключа, сам ключ сервис не знает. Лишние поля записи не
    # запрещены: `extra="forbid"` напечатал бы имя поля, а им по ошибке может стать ключ.
    # Умолчание — отказ: BaseSettings проверяет и умолчания, забытая переменная сервис не открывает.
    api_keys: tuple[ApiKey, ...] = ()

    @field_validator("api_keys")
    @classmethod  # pragma: no mutate — без него pydantic сам обернёт функцию с `cls` в classmethod
    def _keys_are_set_and_unique(cls, api_keys: tuple[ApiKey, ...]) -> tuple[ApiKey, ...]:
        """Повтор — отказ даже у одного тенанта; у двух тенантов владельца ключа решил бы порядок записей."""
        if not api_keys:
            raise ValueError("no API keys: run `make api-key TENANT=acme` and set TRIAGE_API_KEYS")
        # У `<` и `is not` то же поведение: множество не длиннее списка, малые целые — одни объекты.
        if len({entry.hash for entry in api_keys}) != len(api_keys):  # pragma: no mutate — см. выше
            raise ValueError("duplicate hash in API keys")
        return api_keys
