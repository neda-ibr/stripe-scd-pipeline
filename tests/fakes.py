"""In-memory StripeSource for offline tests."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path


class FakeSource:
    """Serves canned objects and records the params of every list call."""

    def __init__(
        self,
        events_iter: Callable[[], Iterator[dict]] | None = None,
        lines: dict[str, list[dict]] | None = None,
        **entities: list[dict],
    ) -> None:
        self.entities = entities
        self.events_iter = events_iter
        self.lines = lines or {}
        self.calls: dict[str, list[dict]] = defaultdict(list)

    @classmethod
    def from_dir(cls, path: Path) -> "FakeSource":
        data = {p.stem: json.loads(p.read_text()) for p in path.glob("*.json")}
        lines = data.pop("invoice_lines", {})
        return cls(lines=lines, **data)

    def list_objects(self, entity: str, params: dict) -> Iterator[dict]:
        self.calls[entity].append(params)
        if entity == "events" and self.events_iter is not None:
            return self.events_iter()
        return iter(self.entities.get(entity, []))

    def list_invoice_lines(self, invoice_id: str) -> Iterator[dict]:
        return iter(self.lines[invoice_id])
