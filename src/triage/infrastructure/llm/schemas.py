"""Wire-DTO модели: ответы `LLMTriage` и `LLMAnswer` — то, что она обязана вернуть, и аргументы инструментов."""

from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from triage.domain.models import Category, Severity

# Шкала по порядку объявления: `StrEnum` сравнивается по строкам ("high" < "low").
RANK = {severity: rank for rank, severity in enumerate(Severity)}


# Поля, которые выбирает модель; `incident_id`, `assignee` и `triager` ставит адаптер (LLM05).
# Комментарий, а не docstring: его pydantic положил бы в схему, и он ушёл бы модели.
class LLMTriage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(min_length=1, max_length=600)
    severity: Severity
    category: Category
    summary: str = Field(min_length=1, max_length=200)
    suggested_actions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=5)
    confidence: float = Field(ge=0, le=1)

    # Не model_validator(mode="after"): он не запускается, если невалидно другое поле, а повтор один — модель
    # должна увидеть обе ошибки сразу.
    @field_validator("severity")
    @classmethod  # pragma: no mutate — без него pydantic сам обернёт функцию с `cls` в classmethod
    def not_below_declared(cls, severity: Severity, info: ValidationInfo) -> Severity:
        """Модель не понижает `severity`, заявленную клиентом (спека 04, раздел 3.2); порог — в контексте."""
        declared = cast(dict[str, Severity], info.context)["declared"]
        if RANK[severity] < RANK[declared]:
            raise ValueError(f"severity must not be below the declared {declared}")
        return severity


# Ответ базы знаний. Цитата — своя модель, а не доменная: лишнее поле и внутри неё — ошибка.
# Комментарии, а не docstring — как у `LLMTriage`.
class LLMCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    quote: str = Field(max_length=300)


class LLMAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(min_length=1, max_length=600)
    answer: str = Field(min_length=1, max_length=1000)
    citations: list[LLMCitation] = Field(max_length=5)
    insufficient_evidence: bool


# Аргументы инструментов: категория из перечисления, а не адрес или путь (спека 04, раздел 4.1).
# Комментарий, а не docstring — как у `LLMTriage`.
class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category
