"""Lightweight thread-safe Prometheus-format metrics registry."""

from __future__ import annotations

from collections import defaultdict
from threading import Lock


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._sums: dict[str, float] = defaultdict(float)
        self._counts: dict[str, int] = defaultdict(int)

    def inc(self, name: str, amount: float = 1.0, **labels: str) -> None:
        label_key = tuple(sorted((k, str(v)) for k, v in labels.items()))
        with self._lock:
            self._counters[(name, label_key)] += amount

    def observe(self, name: str, value: float) -> None:
        with self._lock:
            self._sums[name] += float(value)
            self._counts[name] += 1

    def get_counter(self, name: str, **labels: str) -> float:
        label_key = tuple(sorted((k, str(v)) for k, v in labels.items()))
        with self._lock:
            return self._counters.get((name, label_key), 0.0)

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._sums.clear()
            self._counts.clear()

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            counters = sorted(self._counters.items())
            sums = sorted(self._sums.items())
            counts = dict(self._counts)

        seen_types: set[str] = set()
        for (name, labels), value in counters:
            if name not in seen_types:
                lines.append(f"# TYPE {name} counter")
                seen_types.add(name)
            if labels:
                rendered = ",".join(f'{k}="{_escape(v)}"' for k, v in labels)
                lines.append(f"{name}{{{rendered}}} {value:g}")
            else:
                lines.append(f"{name} {value:g}")

        for name, total in sums:
            lines.append(f"# TYPE {name} summary")
            lines.append(f"{name}_sum {total:.3f}")
            lines.append(f"{name}_count {counts.get(name, 0)}")

        return "\n".join(lines) + ("\n" if lines else "")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


METRICS = MetricsRegistry()
