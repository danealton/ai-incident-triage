# Зависимости

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## Внутренний граф импортов

```mermaid
graph LR
    triage["triage"]
    triage_application["triage.application"]
    triage_application_agent["triage.application.agent"]
    triage_application_investigation["triage.application.investigation"]
    triage_application_knowledge["triage.application.knowledge"]
    triage_application_service["triage.application.service"]
    triage_domain["triage.domain"]
    triage_domain_agent["triage.domain.agent"]
    triage_domain_errors["triage.domain.errors"]
    triage_domain_events["triage.domain.events"]
    triage_domain_knowledge["triage.domain.knowledge"]
    triage_domain_lifecycle["triage.domain.lifecycle"]
    triage_domain_models["triage.domain.models"]
    triage_domain_owners["triage.domain.owners"]
    triage_domain_ports["triage.domain.ports"]
    triage_domain_similarity["triage.domain.similarity"]
    triage_infrastructure["triage.infrastructure"]
    triage_infrastructure_auth["triage.infrastructure.auth"]
    triage_infrastructure_config["triage.infrastructure.config"]
    triage_infrastructure_heuristic["triage.infrastructure.heuristic"]
    triage_infrastructure_llm["triage.infrastructure.llm"]
    triage_infrastructure_llm_agent["triage.infrastructure.llm.agent"]
    triage_infrastructure_llm_answerer["triage.infrastructure.llm.answerer"]
    triage_infrastructure_llm_breaker["triage.infrastructure.llm.breaker"]
    triage_infrastructure_llm_chat["triage.infrastructure.llm.chat"]
    triage_infrastructure_llm_client["triage.infrastructure.llm.client"]
    triage_infrastructure_llm_embeddings["triage.infrastructure.llm.embeddings"]
    triage_infrastructure_llm_errors["triage.infrastructure.llm.errors"]
    triage_infrastructure_llm_prompt["triage.infrastructure.llm.prompt"]
    triage_infrastructure_llm_schemas["triage.infrastructure.llm.schemas"]
    triage_infrastructure_llm_sdk["triage.infrastructure.llm.sdk"]
    triage_infrastructure_llm_tools["triage.infrastructure.llm.tools"]
    triage_infrastructure_mcp["triage.infrastructure.mcp"]
    triage_infrastructure_mcp_client_adapter["triage.infrastructure.mcp.client_adapter"]
    triage_infrastructure_mcp_http["triage.infrastructure.mcp.http"]
    triage_infrastructure_mcp_server["triage.infrastructure.mcp.server"]
    triage_infrastructure_memory["triage.infrastructure.memory"]
    triage_infrastructure_retrieval["triage.infrastructure.retrieval"]
    triage_infrastructure_retrieval_chunking["triage.infrastructure.retrieval.chunking"]
    triage_infrastructure_retrieval_corpus["triage.infrastructure.retrieval.corpus"]
    triage_infrastructure_retrieval_database["triage.infrastructure.retrieval.database"]
    triage_infrastructure_retrieval_fusion["triage.infrastructure.retrieval.fusion"]
    triage_infrastructure_retrieval_index["triage.infrastructure.retrieval.index"]
    triage_infrastructure_retrieval_retriever["triage.infrastructure.retrieval.retriever"]
    triage_main["triage.main"]
    triage_application_agent --> triage_domain_agent
    triage_application_agent --> triage_domain_ports
    triage_application_investigation --> triage_application_agent
    triage_application_investigation --> triage_application_service
    triage_application_investigation --> triage_domain_agent
    triage_application_investigation --> triage_domain_errors
    triage_application_investigation --> triage_domain_knowledge
    triage_application_investigation --> triage_domain_models
    triage_application_investigation --> triage_domain_ports
    triage_application_knowledge --> triage_domain_errors
    triage_application_knowledge --> triage_domain_knowledge
    triage_application_knowledge --> triage_domain_models
    triage_application_knowledge --> triage_domain_ports
    triage_application_service --> triage_domain
    triage_application_service --> triage_domain_errors
    triage_application_service --> triage_domain_events
    triage_application_service --> triage_domain_lifecycle
    triage_application_service --> triage_domain_models
    triage_application_service --> triage_domain_ports
    triage_application_service --> triage_domain_similarity
    triage_domain_events --> triage_domain_models
    triage_domain_knowledge --> triage_domain_errors
    triage_domain_knowledge --> triage_domain_models
    triage_domain_lifecycle --> triage_domain_errors
    triage_domain_lifecycle --> triage_domain_models
    triage_domain_owners --> triage_domain_models
    triage_domain_ports --> triage_domain_agent
    triage_domain_ports --> triage_domain_events
    triage_domain_ports --> triage_domain_knowledge
    triage_domain_ports --> triage_domain_models
    triage_domain_similarity --> triage_domain_knowledge
    triage_domain_similarity --> triage_domain_models
    triage_infrastructure_auth --> triage_domain_knowledge
    triage_infrastructure_auth --> triage_domain_models
    triage_infrastructure_config --> triage_domain_models
    triage_infrastructure_config --> triage_infrastructure_auth
    triage_infrastructure_heuristic --> triage_domain_events
    triage_infrastructure_heuristic --> triage_domain_models
    triage_infrastructure_heuristic --> triage_domain_owners
    triage_infrastructure_llm_agent --> triage_domain_agent
    triage_infrastructure_llm_agent --> triage_infrastructure_llm_chat
    triage_infrastructure_llm_agent --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_answerer --> triage_domain_knowledge
    triage_infrastructure_llm_answerer --> triage_infrastructure_llm_chat
    triage_infrastructure_llm_answerer --> triage_infrastructure_llm_prompt
    triage_infrastructure_llm_answerer --> triage_infrastructure_llm_schemas
    triage_infrastructure_llm_chat --> triage_domain_events
    triage_infrastructure_llm_chat --> triage_infrastructure_config
    triage_infrastructure_llm_chat --> triage_infrastructure_llm_breaker
    triage_infrastructure_llm_chat --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_chat --> triage_infrastructure_llm_sdk
    triage_infrastructure_llm_client --> triage_domain_events
    triage_infrastructure_llm_client --> triage_domain_models
    triage_infrastructure_llm_client --> triage_domain_owners
    triage_infrastructure_llm_client --> triage_domain_ports
    triage_infrastructure_llm_client --> triage_infrastructure_llm_chat
    triage_infrastructure_llm_client --> triage_infrastructure_llm_prompt
    triage_infrastructure_llm_client --> triage_infrastructure_llm_schemas
    triage_infrastructure_llm_client --> triage_infrastructure_llm_tools
    triage_infrastructure_llm_embeddings --> triage_infrastructure_config
    triage_infrastructure_llm_embeddings --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_embeddings --> triage_infrastructure_llm_sdk
    triage_infrastructure_llm_errors --> triage_domain_errors
    triage_infrastructure_llm_prompt --> triage_domain_knowledge
    triage_infrastructure_llm_prompt --> triage_domain_models
    triage_infrastructure_llm_schemas --> triage_domain_models
    triage_infrastructure_llm_sdk --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_tools --> triage_domain_models
    triage_infrastructure_llm_tools --> triage_domain_owners
    triage_infrastructure_llm_tools --> triage_domain_ports
    triage_infrastructure_llm_tools --> triage_infrastructure_llm_schemas
    triage_infrastructure_mcp_client_adapter --> triage_domain_agent
    triage_infrastructure_mcp_client_adapter --> triage_domain_errors
    triage_infrastructure_mcp_client_adapter --> triage_infrastructure_mcp_server
    triage_infrastructure_mcp_http --> triage_infrastructure_mcp_server
    triage_infrastructure_mcp_server --> triage_application_service
    triage_infrastructure_mcp_server --> triage_domain_errors
    triage_infrastructure_mcp_server --> triage_domain_knowledge
    triage_infrastructure_mcp_server --> triage_domain_models
    triage_infrastructure_mcp_server --> triage_domain_ports
    triage_infrastructure_mcp_server --> triage_domain_similarity
    triage_infrastructure_memory --> triage_domain_models
    triage_infrastructure_retrieval_chunking --> triage_domain_knowledge
    triage_infrastructure_retrieval_corpus --> triage_domain_models
    triage_infrastructure_retrieval_corpus --> triage_infrastructure_retrieval_chunking
    triage_infrastructure_retrieval_index --> triage_domain_models
    triage_infrastructure_retrieval_index --> triage_domain_ports
    triage_infrastructure_retrieval_index --> triage_infrastructure_retrieval_chunking
    triage_infrastructure_retrieval_index --> triage_infrastructure_retrieval_corpus
    triage_infrastructure_retrieval_index --> triage_infrastructure_retrieval_database
    triage_infrastructure_retrieval_retriever --> triage_domain_errors
    triage_infrastructure_retrieval_retriever --> triage_domain_knowledge
    triage_infrastructure_retrieval_retriever --> triage_domain_models
    triage_infrastructure_retrieval_retriever --> triage_domain_ports
    triage_infrastructure_retrieval_retriever --> triage_infrastructure_retrieval_database
    triage_infrastructure_retrieval_retriever --> triage_infrastructure_retrieval_fusion
    triage_main --> triage_application_investigation
    triage_main --> triage_application_knowledge
    triage_main --> triage_application_service
    triage_main --> triage_domain_agent
    triage_main --> triage_domain_errors
    triage_main --> triage_domain_events
    triage_main --> triage_domain_knowledge
    triage_main --> triage_domain_models
    triage_main --> triage_infrastructure_auth
    triage_main --> triage_infrastructure_config
    triage_main --> triage_infrastructure_heuristic
    triage_main --> triage_infrastructure_llm_agent
    triage_main --> triage_infrastructure_llm_answerer
    triage_main --> triage_infrastructure_llm_chat
    triage_main --> triage_infrastructure_llm_client
    triage_main --> triage_infrastructure_llm_embeddings
    triage_main --> triage_infrastructure_llm_prompt
    triage_main --> triage_infrastructure_mcp_client_adapter
    triage_main --> triage_infrastructure_mcp_http
    triage_main --> triage_infrastructure_mcp_server
    triage_main --> triage_infrastructure_memory
    triage_main --> triage_infrastructure_retrieval_retriever
```

- **Точки входа** (не импортируются внутри пакета): `triage`, `triage.application`, `triage.infrastructure`, `triage.infrastructure.llm`, `triage.infrastructure.mcp`, `triage.infrastructure.retrieval`, `triage.infrastructure.retrieval.index`, `triage.main`
- **Хабы** (импортируются ≥ 2 модулями): `triage.domain.models` (22), `triage.domain.knowledge` (11), `triage.domain.errors` (10), `triage.domain.ports` (9), `triage.domain.agent` (6), `triage.domain.events` (6), `triage.infrastructure.llm.chat` (4), `triage.infrastructure.llm.errors` (4), `triage.application.service` (3), `triage.domain.owners` (3), `triage.infrastructure.config` (3), `triage.infrastructure.llm.prompt` (3), `triage.infrastructure.llm.schemas` (3), `triage.infrastructure.mcp.server` (3), `triage.domain.similarity` (2), `triage.infrastructure.auth` (2), `triage.infrastructure.llm.sdk` (2), `triage.infrastructure.retrieval.chunking` (2), `triage.infrastructure.retrieval.database` (2)

## Сторонние пакеты

Из `pyproject.toml`; ограничения и версии — там же и в `uv.lock`.

| Пакет | Группа | Где используется |
| :--- | :--- | :--- |
| `fastapi` | runtime | `src/triage/main.py`, `tests/apps.py`, `tests/investigation_app.py`, `tests/knowledge_app.py`, `tests/test_api_auth.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge.py`, `tests/test_api_knowledge_breaker.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_mcp.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_app_knowledge.py`, `tests/test_llm_unreadable_frames.py` |
| `httpx2` | runtime | `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/embeddings.py`, `src/triage/infrastructure/llm/sdk.py`, `src/triage/main.py`, `tests/apps.py`, `tests/investigation_app.py`, `tests/knowledge_app.py`, `tests/llm_fakes.py`, `tests/test_api_auth.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge.py`, `tests/test_api_knowledge_breaker.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_mcp.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_app_knowledge.py`, `tests/test_embeddings.py`, `tests/test_embeddings_errors.py`, `tests/test_llm.py`, `tests/test_llm_agent.py`, `tests/test_llm_answer.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py` |
| `mcp` | runtime | `src/triage/infrastructure/mcp/client_adapter.py`, `src/triage/infrastructure/mcp/http.py`, `src/triage/infrastructure/mcp/server.py`, `tests/mcp_fakes.py`, `tests/test_api_mcp.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_isolation.py`, `tests/test_mcp_server.py` |
| `openai` | runtime | `src/triage/infrastructure/llm/agent.py`, `src/triage/infrastructure/llm/answerer.py`, `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/client.py`, `src/triage/infrastructure/llm/embeddings.py`, `src/triage/infrastructure/llm/sdk.py`, `src/triage/infrastructure/llm/tools.py`, `tests/test_llm.py` |
| `pydantic` | runtime | `src/triage/application/investigation.py`, `src/triage/domain/agent.py`, `src/triage/domain/events.py`, `src/triage/domain/knowledge.py`, `src/triage/domain/models.py`, `src/triage/domain/similarity.py`, `src/triage/infrastructure/auth.py`, `src/triage/infrastructure/config.py`, `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/embeddings.py`, `src/triage/infrastructure/llm/schemas.py`, `src/triage/infrastructure/llm/sdk.py`, `src/triage/infrastructure/llm/tools.py`, `src/triage/infrastructure/mcp/server.py`, `src/triage/main.py`, `tests/test_agent_runner.py`, `tests/test_app.py`, `tests/test_config.py`, `tests/test_embeddings.py`, `tests/test_knowledge.py`, `tests/test_knowledge_service.py`, `tests/test_llm.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_breaker.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_mcp_server.py`, `tests/test_models.py`, `tests/test_similarity.py` |
| `pydantic-settings` | runtime | `src/triage/infrastructure/config.py`, `tests/apps.py` |
| `uvicorn` | runtime | `src/triage/__init__.py` |
| `cosmic-ray` | dev | `tests/test_make_mutants.py` |
| `coverage` | dev | CLI в `Makefile` |
| `hypothesis` | dev | `tests/conftest.py`, `tests/test_api_fuzz.py`, `tests/test_chunking.py`, `tests/test_index.py`, `tests/test_llm_answer.py`, `tests/test_properties.py`, `tests/test_retriever.py` |
| `import-linter` | dev | напрямую не импортируется |
| `mutmut` | dev | CLI в `Makefile` |
| `mypy` | dev | CLI в `Makefile` |
| `pip-audit` | dev | CLI в `Makefile` |
| `pytest` | dev | `tests/conftest.py`, `tests/leaks.py`, `tests/llm_fakes.py`, `tests/test_agent_runner.py`, `tests/test_api.py`, `tests/test_api_auth.py`, `tests/test_api_contract.py`, `tests/test_api_fuzz.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge.py`, `tests/test_api_knowledge_breaker.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_mcp.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_app_knowledge.py`, `tests/test_auth.py`, `tests/test_body_limit.py`, `tests/test_chunking.py`, `tests/test_ci_workflow.py`, `tests/test_config.py`, `tests/test_corpus.py`, `tests/test_embeddings.py`, `tests/test_embeddings_errors.py`, `tests/test_index.py`, `tests/test_investigation.py`, `tests/test_investigation_approval.py`, `tests/test_knowledge.py`, `tests/test_knowledge_corpus.py`, `tests/test_knowledge_service.py`, `tests/test_lifecycle.py`, `tests/test_llm.py`, `tests/test_llm_agent.py`, `tests/test_llm_answer.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_investigation_prompt.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_quotes.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py`, `tests/test_make_api_key.py`, `tests/test_make_mutants.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_isolation.py`, `tests/test_mcp_server.py`, `tests/test_memory.py`, `tests/test_models.py`, `tests/test_properties.py`, `tests/test_retriever.py`, `tests/test_retriever_stats.py`, `tests/test_service.py`, `tests/test_similarity.py`, `tests/test_validation.py` |
| `pyyaml` | dev | напрямую не импортируется |
| `ruff` | dev | CLI в `Makefile` |
| `schemathesis` | dev | `tests/test_api_fuzz.py` |

## Импортируются, но не объявлены в `pyproject.toml`

- `anyio` — в `src/triage/infrastructure/mcp/server.py`, `tests/mcp_fakes.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_mcp_client_adapter.py`
- `apps` — в `tests/conftest.py`, `tests/knowledge_app.py`, `tests/test_api.py`, `tests/test_api_auth.py`, `tests/test_api_contract.py`, `tests/test_api_fuzz.py`, `tests/test_api_knowledge.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_app_knowledge.py`, `tests/test_body_limit.py`, `tests/test_config.py`, `tests/test_embeddings.py`, `tests/test_embeddings_errors.py`, `tests/test_llm.py`, `tests/test_llm_agent.py`, `tests/test_llm_answer.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py`, `tests/test_make_index.py`, `tests/test_properties.py`, `tests/test_validation.py`
- `fakes` — в `tests/investigation_fakes.py`, `tests/knowledge_app.py`, `tests/mcp_fakes.py`, `tests/test_agent_runner.py`, `tests/test_api.py`, `tests/test_api_investigation.py`, `tests/test_api_mcp.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app_knowledge.py`, `tests/test_corpus.py`, `tests/test_embeddings.py`, `tests/test_heuristic.py`, `tests/test_index.py`, `tests/test_investigation.py`, `tests/test_investigation_approval.py`, `tests/test_knowledge.py`, `tests/test_knowledge_service.py`, `tests/test_lifecycle.py`, `tests/test_llm.py`, `tests/test_llm_agent.py`, `tests/test_llm_breaker.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_investigation_prompt.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tools.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_isolation.py`, `tests/test_mcp_server.py`, `tests/test_memory.py`, `tests/test_retriever.py`, `tests/test_retriever_stats.py`, `tests/test_service.py`, `tests/test_similarity.py`
- `investigation_app` — в `tests/test_api_investigation.py`, `tests/test_api_mcp.py`
- `investigation_fakes` — в `tests/test_investigation.py`, `tests/test_investigation_approval.py`
- `knowledge_app` — в `tests/test_api_fuzz.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge.py`, `tests/test_api_knowledge_breaker.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_mcp.py`, `tests/test_llm_unreadable_frames.py`
- `leaks` — в `tests/test_api_auth.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_mcp.py`, `tests/test_app_knowledge.py`, `tests/test_config.py`, `tests/test_investigation.py`, `tests/test_llm_agent.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_server.py`
- `llm_fakes` — в `tests/conftest.py`, `tests/investigation_app.py`, `tests/knowledge_app.py`, `tests/test_api_auth.py`, `tests/test_api_investigation.py`, `tests/test_api_knowledge_breaker.py`, `tests/test_api_knowledge_isolation.py`, `tests/test_api_knowledge_unavailable.py`, `tests/test_api_stream.py`, `tests/test_app.py`, `tests/test_llm.py`, `tests/test_llm_agent.py`, `tests/test_llm_answer.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_quotes.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py`
- `llm_records` — в `tests/test_api_stream.py`, `tests/test_app.py`, `tests/test_llm_agent.py`, `tests/test_llm_answer.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_unreadable_frames.py`
- `mcp_fakes` — в `tests/test_api_mcp.py`, `tests/test_llm_agent.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_isolation.py`, `tests/test_mcp_server.py`
- `mcp_types` — в `src/triage/infrastructure/mcp/client_adapter.py`, `src/triage/infrastructure/mcp/server.py`, `tests/mcp_fakes.py`, `tests/test_mcp_client_adapter.py`, `tests/test_mcp_isolation.py`, `tests/test_mcp_server.py`
- `pydantic_core` — в `src/triage/infrastructure/llm/agent.py`, `src/triage/infrastructure/llm/chat.py`
- `starlette` — в `src/triage/infrastructure/mcp/http.py`
- `test_api_stream` — в `tests/test_llm_frames.py`
- `test_app` — в `tests/test_llm_breaker.py`, `tests/test_llm_frames.py`, `tests/test_llm_unreadable_frames.py`
- `test_knowledge` — в `tests/test_knowledge_service.py`
- `test_llm` — в `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py`
- `test_llm_answer` — в `tests/test_llm_answer_breaker.py`, `tests/test_llm_answer_retry.py`, `tests/test_llm_quotes.py`
- `test_llm_breaker` — в `tests/test_llm_agent.py`, `tests/test_llm_answer_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`, `tests/test_llm_unreadable_frames.py`
- `test_llm_recent_incidents` — в `tests/test_llm_events.py`
- `test_llm_tool_calls` — в `tests/test_llm_cancel.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`
- `test_llm_tool_output` — в `tests/test_llm_recent_incidents.py`
- `test_llm_tools` — в `tests/test_llm_cancel.py`, `tests/test_llm_events.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`
- `test_retriever` — в `tests/test_retriever_stats.py`
- `yaml` — в `tests/test_ci_workflow.py`
