"""The family's lists, each as a to-do list."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Eo1ConfigEntry
from .family import FamilyCoordinator, FamilyEntity, add_from_family


async def async_setup_entry(hass: HomeAssistant, entry: Eo1ConfigEntry, add: AddConfigEntryEntitiesCallback) -> None:
    family = entry.runtime_data.family
    add_from_family(entry, add, "todo", "list", "lists", lambda key: FamilyList(family, entry, key))


class FamilyList(FamilyEntity, TodoListEntity):
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.MOVE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    )

    def __init__(self, coordinator: FamilyCoordinator, entry: Eo1ConfigEntry, key: str) -> None:
        super().__init__(coordinator, entry, f"list_{key}")
        self._key = key

    @property
    def name(self) -> str:
        return self._record("lists", self._key).get("title", "")

    @property
    def _items(self) -> list[dict[str, Any]]:
        return self._record("lists", self._key).get("items", [])

    @property
    def todo_items(self) -> list[TodoItem] | None:
        if self.coordinator.data is None:
            return None
        return [
            TodoItem(
                summary=i["text"],
                uid=i["key"],
                status=TodoItemStatus.COMPLETED if i["done"] else TodoItemStatus.NEEDS_ACTION,
                due=date.fromisoformat(i["due"]) if i.get("due") else None,
            )
            for i in self._items
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        last = max((i.get("order", 0) for i in self._items), default=-1)
        new = {"list": self._key, "text": item.summary, "done": _done(item), "order": last + 1}
        if item.due:
            new["due"] = _day(item)
        await self.coordinator.edit({"coll": "items", "key": f"h{uuid.uuid4().hex}", "set": new})

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Sends only what is different."""
        now = next((i for i in self._items if i["key"] == item.uid), {})
        new = {"done": _done(item), "due": _day(item)}
        if item.summary:
            new["text"] = item.summary
        was = {"done": now.get("done"), "due": now.get("due") or "", "text": now.get("text")}
        if new := {k: v for k, v in new.items() if v != was[k]}:
            await self.coordinator.edit({"coll": "items", "key": item.uid, "set": {"list": self._key} | new})

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        base = self.coordinator.rev
        await self.coordinator.edit(*({"coll": "items", "key": u, "delete": True, "base": base} for u in uids))

    async def async_move_todo_item(self, uid: str, previous_uid: str | None = None) -> None:
        """Between its new neighbours; when there is no number between them, all get new ones."""
        rest = [i for i in self._items if i["key"] != uid]
        at = next((n + 1 for n, i in enumerate(rest) if i["key"] == previous_uid), 0)
        before = rest[at - 1].get("order", 0) if at else None
        after = rest[at].get("order", 0) if at < len(rest) else None
        if before is None:
            orders = {uid: after - 1 if after is not None else 0}
        elif after is None:
            orders = {uid: before + 1}
        elif before < (middle := (before + after) / 2) < after:
            orders = {uid: middle}
        else:
            keys = [i["key"] for i in rest]
            orders = {key: n for n, key in enumerate([*keys[:at], uid, *keys[at:]])}
        await self.coordinator.edit(*({"coll": "items", "key": k, "set": {"order": o}} for k, o in orders.items()))


def _done(item: TodoItem) -> bool:
    return item.status == TodoItemStatus.COMPLETED


def _day(item: TodoItem) -> str:
    return item.due.isoformat()[:10] if item.due else ""
