"""Circuit breaker LLM-адаптера: после серии отказов провайдера 30 с не пускает вызовы, затем пробует один."""

import threading
from collections.abc import Callable

# Решение спеки (раздел 2.4), а не настройки.
FAILURE_THRESHOLD = 3
COOLDOWN_SECONDS = 30


class CircuitBreaker:
    """Отказы подряд и момент, до которого вызовы не пускаются; методы — из потоков пула под одним lock."""

    # Без начального значения: читается только после третьего отказа, когда его уже записал failed().
    _open_until: float

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0

    def allow(self) -> bool:
        """Пускать ли вызов; пробный вызов после паузы продлевает её — одна проба на окно (аренда)."""
        with self._lock:
            if self._failures < FAILURE_THRESHOLD:
                return True
            now = self._clock()
            if now < self._open_until:
                return False
            self._open_until = now + COOLDOWN_SECONDS
            return True

    def succeeded(self) -> None:
        """Провайдер дал ответ (в том числе не по схеме), а не только фазу инструментов триажа: серия отказов обнуляется."""
        with self._lock:
            self._failures = 0

    def failed(self) -> None:
        """Отказ провайдера: с третьего подряд вызовы не пускаются 30 с от этого момента."""
        with self._lock:
            self._failures += 1
            if self._failures >= FAILURE_THRESHOLD:
                self._open_until = self._clock() + COOLDOWN_SECONDS
