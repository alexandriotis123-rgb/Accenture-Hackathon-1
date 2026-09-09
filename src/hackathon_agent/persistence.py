"""Checkpointing.

State has to survive between HTTP requests: `interrupt()` suspends a run during
approval and a later request resumes it. That needs a checkpointer, and the
checkpointer needs to know how to serialise our Pydantic contracts -- otherwise
LangGraph falls back to an implicit allowance that newer versions block.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from hackathon_agent.config import get_settings

def _contract_types() -> tuple[type, ...]:
    """Every Pydantic model and enum we persist.

    Derived by introspecting `contracts` rather than hand-listed, so adding a
    model to the state cannot silently break checkpoint round-tripping.
    """
    import enum
    import inspect

    from pydantic import BaseModel

    from hackathon_agent import contracts

    types: list[type] = []
    for _, obj in inspect.getmembers(contracts, inspect.isclass):
        if obj.__module__ != contracts.__name__:
            continue
        if issubclass(obj, (BaseModel, enum.Enum)):
            types.append(obj)
    return tuple(types)


ALLOWED_TYPES = _contract_types()


def make_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=ALLOWED_TYPES)


def memory_checkpointer() -> MemorySaver:
    """In-process checkpointer, used by tests and the CLI."""
    return MemorySaver(serde=make_serde())


def sqlite_checkpointer(path: str | None = None) -> Any:
    """Durable checkpointer used by the API.

    `check_same_thread=False` because FastAPI dispatches sync endpoints across
    a thread pool; SqliteSaver serialises its own access.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver

    db_path = path or get_settings().checkpoint_db
    conn = sqlite3.connect(db_path, check_same_thread=False)
    return SqliteSaver(conn, serde=make_serde())
