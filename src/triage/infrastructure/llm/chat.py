"""`ChatModel`: один вызов модели через OpenAI-compatible SDK — запрос, чтение стрима, запись в лог, breaker; ответ по схеме с повтором и ход с инструментами без него."""

import logging
import time
from collections.abc import Callable, Generator
from typing import Any, NamedTuple

import httpx2
import openai
import pydantic
from openai.types.chat import (
    ChatCompletionChunk,
    ChatCompletionFunctionToolParam,
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
)
from openai.types.shared_params import ResponseFormatJSONSchema
from pydantic import BaseModel, ConfigDict
from pydantic_core import from_json

from triage.domain.events import Delta
from triage.infrastructure.config import Settings
from triage.infrastructure.llm.breaker import CircuitBreaker
from triage.infrastructure.llm.errors import (
    LLMContractError,
    LLMUnavailableError,
)
from triage.infrastructure.llm.sdk import sdk_client, unavailable

# Сообщение отказа без вызова модели: breaker открыт (спека 04, раздел 2.4).
CIRCUIT_OPEN = "circuit open"
# Кадр стрима, который не декодируется (спека 04, раздел 3.3): нарушение протокола, повтор не исправит.
BROKEN_FRAME = "broken stream frame"
# Кадр валидного JSON чужой формы (спека 06, раздел 5): не объект, нет обязательного поля или поле, которое адаптер
# читает, — не того типа.
FOREIGN_FRAME = "foreign stream frame"
# Вызов модели прерван закрытием потока — клиент ушёл (спека 04, раздел 2.3).
CANCELLED = "cancelled"
# Ответ, который повтор не исправит (спека 04, раздел 3.3); в сообщении — наш литерал, а не текст модели
# или значение провайдера.
REFUSAL = "refusal"
STOPPED: dict[str | None, str] = {"length": "finish_reason length", "content_filter": "finish_reason content_filter"}
# Ответ не по схеме или отвергнут `accept` (правило цитат — спека 06, раздел 5) и после повтора; текст ошибок — в запросе модели, не в сообщении.
INVALID_ANSWER = "invalid answer"
# Стрим закончился без причины остановки: ответ обрезан (спека 07, раздел 4).
UNFINISHED = "no finish_reason"
# Попытки structured output (спека 04, раздел 3.3): ответ и один повтор; номер — в записи `triage.llm`.
ATTEMPTS = (1, 2)
# Константа, а не литерал: регистр имени кодека неразличим — эквивалентные мутанты `"UTF-16"`.
UTF_16 = "utf-16"

# Имя из спеки (раздел 2.3), а не __name__: по нему записи вызовов модели находят в логе.
logger = logging.getLogger("triage.llm")


# Модель только тех полей кадра, которые адаптер читает, — прямо на объекте SDK: SDK значение, которое не проходит
# его проверку, оставляет как есть. Целые — по правилу SDK: `true`, `12.0`, `"12"` — целое (цикл 1в спеки 06).
# Полная схема SDK отвергла бы и формы, которые адаптер не читает (журнал спеки 04, цикл 1в спеки 06).
class _Function(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    name: str | None = None
    arguments: str | None = None


class _ToolCallPart(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    index: int
    id: str | None = None
    function: _Function | None = None


class _Delta(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    content: str | None = None
    refusal: str | None = None
    tool_calls: list[_ToolCallPart] | None = None


class _Choice(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    delta: _Delta
    finish_reason: str | None = None


class _Usage(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _Frame(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    # Варианты ответа — без модели: читается только первый, его проверяет `_Choice`.
    choices: list[Any] | None = None
    usage: _Usage | None = None


class _BrokenFrame(Exception):
    """Кадр, который SDK не разобрал: сигнал чтения стрима вызову модели, без исключения SDK и кадра."""


class _ForeignFrame(Exception):
    """Кадр чужой формы: сигнал чтения стрима вызову модели, без ValidationError и значения кадра."""


class Reply(NamedTuple):
    """Дочитанный стрим: склеенные `content`, `refusal` и вызовы инструментов, `finish_reason` и `usage`."""

    content: str
    refusal: str
    finish_reason: str | None
    usage: _Usage | None
    tool_calls: list[ChatCompletionMessageFunctionToolCallParam]


class Rejected(NamedTuple):
    """Ответ по схеме, но негодный: `feedback` — текст ошибок для модели."""

    feedback: str


class ChatModel:
    """Вызовы модели, breaker — один на экземпляр; `http_client` и `clock` — швы для тестов.

    `subject` вызовов — идентификатор для записи `triage.llm`, как он идёт в неё: `incident_id=…`, `chunk_ids=…`.
    """

    def __init__(
        self,
        settings: Settings,
        http_client: httpx2.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = sdk_client(
            settings.llm_base_url, settings.llm_api_key, settings.llm_timeout_seconds, http_client
        )
        self._model = settings.llm_model
        self._max_tokens = settings.llm_max_tokens
        self._reasoning_effort = settings.llm_reasoning_effort
        self._clock = clock
        self._breaker = CircuitBreaker(clock)

    @property
    def max_tokens(self) -> int:
        """Предел токенов одного ответа."""
        return self._max_tokens

    def admit(self, subject: str) -> None:
        """Breaker открыт — запись и `LLMUnavailableError` без вызова модели."""
        if not self._breaker.allow():
            logger.info("llm call rejected %s model=%s error=%s", subject, self._model, CIRCUIT_OPEN)
            raise LLMUnavailableError(CIRCUIT_OPEN)

    def answer[Parsed, Result](
        self,
        subject: str,
        messages: list[ChatCompletionMessageParam],
        response_format: ResponseFormatJSONSchema,
        parse: Callable[[str], Parsed],
        accept: Callable[[Parsed], Result | Rejected],
    ) -> Generator[Delta, None, Result]:
        """Ответ модели, который прошёл `parse` (схема, `ValidationError`) и `accept`, не больше одного повтора."""
        for attempt in ATTEMPTS:
            reply = yield from self.request(
                subject, messages, f"phase=answer attempt={attempt}", response_format=response_format
            )
            # Провайдер ответил: негодный ответ — ошибка контракта, а не отказ (спека 04, раздел 2.4).
            self._breaker.succeeded()
            # До разбора: обрезанный или отклонённый ответ — не повод для повтора.
            self._accept(reply)
            # В `except` — только текст ошибок без `input` (в `loc` бывает имя ключа из ответа — текст идёт только
            # модели); повтор и `raise` — вне блока: иначе в `__context__` ошибки и в `sys.exc_info()` записи
            # попытки 2 была бы ValidationError с ответом.
            try:
                parsed = parse(reply.content)
            except pydantic.ValidationError as invalid:
                feedback = invalid.json(include_input=False, include_url=False)
            else:
                result = accept(parsed)
                if not isinstance(result, Rejected):
                    return result
                feedback = result.feedback
            messages = [
                *messages,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": feedback},
            ]
        raise LLMContractError(INVALID_ANSWER)

    def turn(
        self,
        subject: str,
        messages: list[ChatCompletionMessageParam],
        step: str,
        tools: list[ChatCompletionFunctionToolParam],
    ) -> Reply:
        """Законченный ход модели с инструментами, без повтора; вызовы и текст не разобраны."""
        reply = result_of(self.request(subject, messages, step, tools=tools))
        self._accept(reply)
        if reply.finish_reason is None:
            raise LLMContractError(UNFINISHED)
        return reply

    def _accept(self, reply: Reply) -> None:
        """Обрезанный или отклонённый ответ — ошибка контракта."""
        if reply.refusal:
            raise LLMContractError(REFUSAL)
        if reply.finish_reason in STOPPED:
            raise LLMContractError(STOPPED[reply.finish_reason])

    def request(
        self,
        subject: str,
        messages: list[ChatCompletionMessageParam],
        step: str,
        *,
        tools: list[ChatCompletionFunctionToolParam] | openai.Omit = openai.omit,
        response_format: ResponseFormatJSONSchema | openai.Omit = openai.omit,
    ) -> Generator[Delta, None, Reply]:
        """Один вызов модели с записью `triage.llm`; отказ провайдера, битый кадр и кадр чужой формы — ошибка адаптера.

        Закрытие генератора отменяет вызов: соединение закрыто, в записи `cancelled`.

        `step` — фаза и номер вызова в ней, как они идут в запись.
        """
        start = self._clock()
        # Ошибка адаптера создаётся в `except`, а записывается и поднимается после `try`: исключение SDK хранит
        # тело ответа (`.body`, `.response`) или кадр (`.doc`, `.object`), а `raise` и запись внутри `except` отдали
        # бы его трекеру ошибок (`__context__`, текущее исключение). Имя не `error`: `except … as error` его удаляет.
        adapter_error: LLMUnavailableError | LLMContractError | None = None
        try:
            stream = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                max_tokens=self._max_tokens,
                temperature=0,
                # None ушёл бы в тело как null: облачной модели без reasoning параметр не нужен.
                reasoning_effort=openai.omit if self._reasoning_effort is None else self._reasoning_effort,
                tools=tools,
                response_format=response_format,
                stream=True,
                # Без опции Ollama не шлёт usage в стриме; с ней — отдельным последним чанком без choices.
                stream_options={"include_usage": True},
            )
            # `with`: при закрытии потока SDK сам соединение не закрывает — провайдер генерировал бы в пустоту.
            with stream:
                # С инструментами текст частями не показываем: у триажа он не ответ, агенту нужен целиком.
                reply = yield from _read_stream(stream, shows_summary=tools is openai.omit)
        except openai.APIError as error:
            # Базовый APIError, а не три класса спеки: событие ошибки посреди стрима — голый APIError.
            adapter_error = unavailable(error)
            self._breaker.failed()
        except _BrokenFrame:
            # Стрим не дочитан — не ответ; не openai.APIError — не отказ: breaker не меняется (спека 04, раздел 2.4).
            adapter_error = LLMContractError(BROKEN_FRAME)
        except _ForeignFrame:
            # Как битый кадр: стрим не дочитан, отказа провайдера нет — breaker не меняется.
            adapter_error = LLMContractError(FOREIGN_FRAME)
        except GeneratorExit:
            # Запись — здесь: после `try` закрытый генератор не продолжится. Отказа нет — breaker не меняется.
            self._log_failed(subject, step, CANCELLED, start)
            raise
        if adapter_error is not None:
            self._log_failed(subject, step, adapter_error, start)
            raise adapter_error
        # Значения провайдера — через %r: строку `finish_reason` не проверяет ни SDK, ни адаптер — перевод строки
        # подделал бы запись.
        # Запись — до проверок и разбора ответа: вызов модели удался, даже если ответ нарушает контракт.
        logger.info(
            "llm call %s model=%s %s finish_reason=%r latency_ms=%d input_tokens=%r output_tokens=%r",
            subject,
            self._model,
            step,
            reply.finish_reason,
            self._elapsed_ms(start),
            None if reply.usage is None else reply.usage.prompt_tokens,
            None if reply.usage is None else reply.usage.completion_tokens,
        )
        return reply

    def _log_failed(self, subject: str, step: str, error: Exception | str, start: float) -> None:
        logger.info(
            "llm call failed %s model=%s %s error=%s latency_ms=%d",
            subject,
            self._model,
            step,
            error,
            self._elapsed_ms(start),
        )

    def _elapsed_ms(self, start: float) -> int:
        """Миллисекунды от `start`: с ретраями и паузами SDK, до конца чтения стрима, отказа или отмены, вместе с ожиданием потребителя событий."""
        return round((self._clock() - start) * 1000)


def result_of[Result](stream: Generator[Delta, None, Result]) -> Result:
    """Результат потока; события генерации не нужны."""
    results: list[Result] = []

    def whole() -> Generator[Delta]:
        results.append((yield from stream))

    list(whole())
    return results[0]


def _frames(stream: openai.Stream[ChatCompletionChunk]) -> Generator[ChatCompletionChunk]:
    """Кадры стрима. SDK разбирает кадр голым `json.loads`: битый JSON, байты не из UTF-8 и целое длиннее 4300 цифр —
    `ValueError`, вложенность в сотни тысяч — `RecursionError`. В `try` — только чтение SDK: ошибка нашего кода — баг."""
    try:
        yield from stream
        return
    except (ValueError, RecursionError):
        # Сигнал — вне блока: в `__context__` осталось бы исключение SDK с кадром.
        pass
    raise _BrokenFrame


def _read_stream(
    stream: openai.Stream[ChatCompletionChunk], *, shows_summary: bool
) -> Generator[Delta, None, Reply]:
    """Стрим до конца, чанки склеены; с `shows_summary` — части `summary` по мере генерации."""
    shown = 0
    parts: list[str] = []
    refusals: list[str] = []
    finish_reason: str | None = None
    usage: _Usage | None = None
    calls: dict[int, ChatCompletionMessageFunctionToolCallParam] = {}
    # Обрыв стрима, событие ошибки в нём и битый кадр SDK бросает здесь, при чтении.
    for chunk in _frames(stream):
        # usage — последнего чанка: так его шлют Ollama и OpenAI.
        usage, choice = _readable(chunk)
        # Фильтр по choices, а не по usage: провайдер может прислать usage и в чанке с текстом.
        # Первый чанк несёт только роль, последний с choices — только finish_reason: content у них None.
        if choice is not None:
            parts.append(choice.delta.content or "")
            refusals.append(choice.delta.refusal or "")
            # Последняя непустая: чанк без причины после `stop` ответа не обрезает (спека 07, Negative Constraints).
            finish_reason = choice.finish_reason or finish_reason
            for part in choice.delta.tool_calls or ():
                _add_part(calls, part)
        draft = _draft_summary("".join(parts)) if shows_summary else ""
        if len(draft) > shown:
            yield Delta(text=draft[shown:])
            shown = len(draft)
    tool_calls = [_well_formed_call(call) for call in calls.values()]
    return Reply(_well_formed("".join(parts)), "".join(refusals), finish_reason, usage, tool_calls)


def _readable(chunk: ChatCompletionChunk) -> tuple[_Usage | None, _Choice | None]:
    """`usage` и первый вариант ответа кадра; чужая форма — `_ForeignFrame`.

    В `try` — только проверка кадра: ValidationError нашего кода дальше по чтению — баг, а не кадр чужой формы.
    """
    try:
        frame = _Frame.model_validate(chunk)
        readable = (frame.usage, _Choice.model_validate(frame.choices[0]) if frame.choices else None)
    except pydantic.ValidationError:
        # Сигнал — вне блока, без цепочки: ValidationError со значением кадра за пределами функции не нужна
        # (ошибку адаптера `request` всё равно создаёт заново).
        readable = None
    if readable is None:
        raise _ForeignFrame
    return readable


def _draft_summary(content: str) -> str:
    """`summary` из начала JSON ответа; пустая строка, если его ещё нет или его не достать."""
    try:
        answer = from_json(_well_formed(content), allow_partial="trailing-strings")
    except ValueError:
        return ""
    summary = answer.get("summary") if isinstance(answer, dict) else None
    return summary if isinstance(summary, str) else ""


def _well_formed(text: str) -> str:
    """Текст, который кодируется в UTF-8: пара суррогатов — один символ, одиночный — U+FFFD.

    Только после склейки: пару провайдер режет между чанками.
    """
    return text.encode(UTF_16, "surrogatepass").decode(UTF_16, "replace")


def _well_formed_call(call: ChatCompletionMessageFunctionToolCallParam) -> ChatCompletionMessageFunctionToolCallParam:
    function = call["function"]
    return {
        **call,
        "id": _well_formed(call["id"]),
        "function": {"name": _well_formed(function["name"]), "arguments": _well_formed(function["arguments"])},
    }


def _add_part(calls: dict[int, ChatCompletionMessageFunctionToolCallParam], part: _ToolCallPart) -> None:
    """Часть вызова — к вызову с тем же `index`: OpenAI режет `arguments`, `id` и `name` шлёт один раз."""
    call = calls.setdefault(part.index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    call["id"] += part.id or ""
    if part.function is not None:
        call["function"]["name"] += part.function.name or ""
        call["function"]["arguments"] += part.function.arguments or ""
