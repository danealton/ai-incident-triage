"""Пакет сервиса триажа; `main()` — запуск uvicorn (CLI `triage`)."""


def main() -> None:
    import uvicorn

    uvicorn.run("triage.main:app", host="127.0.0.1", port=8000)
