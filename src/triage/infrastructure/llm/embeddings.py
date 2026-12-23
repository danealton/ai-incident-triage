"""`NomicEmbeddings`: векторы документов и вопросов от `nomic-embed-text` через OpenAI-compatible SDK."""

from collections.abc import Sequence

import httpx2
import openai
from pydantic import BaseModel

from triage.infrastructure.config import Settings
from triage.infrastructure.llm.sdk import CONNECT_TIMEOUT_SECONDS, sdk_client

MODEL = "nomic-embed-text"
# Модель обучена с этими префиксами: без них вопрос и документ ложатся в пространство иначе.
DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "
# Решение спеки 06 (раздел 7): вопрос держит поток общего пула, а Ollama, загружая модель чата, отвечает до 10 с.
QUESTION_TIMEOUT_SECONDS = 15


class _Item(BaseModel):
    index: int
    embedding: list[float]


class _Response(BaseModel):
    data: list[_Item]


class NomicEmbeddings:
    """Адаптер `EmbeddingPort`; вызовы — без ключа, `http_client` — шов для тестов."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx2.Client | None = None,  # pragma: no mutate — аннотация не вычисляется (PEP 649)
    ) -> None:
        self._documents_client = sdk_client(
            settings.embedding_base_url, None, settings.llm_timeout_seconds, http_client
        )
        self._question_client = self._documents_client.with_options(
            timeout=httpx2.Timeout(QUESTION_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        )

    @property
    def model(self) -> str:
        return f"{MODEL} {DOCUMENT_PREFIX}"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return _embed(self._documents_client, [DOCUMENT_PREFIX + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        [vector] = _embed(self._question_client, [QUERY_PREFIX + text])
        return vector


def _embed(client: openai.OpenAI, texts: list[str]) -> list[list[float]]:
    """Векторы в порядке `texts`: порядок в ответе — дело провайдера, верен только `index`."""
    # Сырое тело: на неразборчивом ответе SDK бросает разные исключения, наша модель на нём и на чужой форме — одно.
    response = client.embeddings.with_raw_response.create(model=MODEL, input=texts, encoding_format="float")
    items = _Response.model_validate_json(response.content).data
    return [item.embedding for item in sorted(items, key=lambda item: item.index)]
