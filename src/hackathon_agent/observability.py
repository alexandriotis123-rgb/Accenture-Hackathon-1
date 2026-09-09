"""Langfuse tracing (handout section 7).

A judge should be able to open one trace and see the whole run: every graph
node, every tool call, every LLM call with its latency and token usage, and any
error path taken. LangGraph emits callback events for each node, so attaching
the Langfuse handler to the run config gives us the node/LLM structure for
free; tool spans are added explicitly because our tools are plain functions
rather than LangChain tools.

Tracing is strictly optional at runtime: if Langfuse is not configured or is
unreachable, the workflow runs unchanged with tracing disabled. Observability
must never be able to take the agent down.
"""

from __future__ import annotations

import logging
from typing import Any

from hackathon_agent.config import get_settings

logger = logging.getLogger(__name__)

_CLIENT: Any | None = None
_INIT_FAILED = False


def get_client() -> Any | None:
    """Return a configured Langfuse client, or None if unavailable."""
    global _CLIENT, _INIT_FAILED
    if _CLIENT is not None or _INIT_FAILED:
        return _CLIENT

    settings = get_settings()
    if not settings.langfuse_configured:
        logger.info("Langfuse not configured; tracing disabled")
        _INIT_FAILED = True
        return None

    try:
        from langfuse import Langfuse

        _CLIENT = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        logger.info("Langfuse tracing enabled (host=%s)", settings.langfuse_host)
        return _CLIENT
    except Exception as exc:  # noqa: BLE001 - tracing must never break the agent
        logger.warning("Langfuse unavailable (%s); continuing without tracing", exc)
        _INIT_FAILED = True
        return None


def callback_handlers() -> list[Any]:
    """Callback handlers to attach to a graph run, or [] when disabled."""
    if get_client() is None:
        return []
    try:
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Langfuse callback handler unavailable (%s)", exc)
        return []


def run_config(
    incident_id: str, thread_id: str | None = None, **metadata: Any
) -> dict[str, Any]:
    """Build the LangGraph run config, including tracing when available.

    The incident ID doubles as the Langfuse session ID, so the initial run and
    any post-approval resume land in the same session and can be read as one
    story rather than as unrelated traces.
    """
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id or incident_id},
        "recursion_limit": 50,
    }
    handlers = callback_handlers()
    if handlers:
        config["callbacks"] = handlers
        config["metadata"] = {
            "langfuse_session_id": incident_id,
            "langfuse_tags": ["incident-resolution"],
            "incident_id": incident_id,
            **metadata,
        }
    return config


_WARNED: set[str] = set()


def _warn_once(what: str, exc: Exception) -> None:
    """Log a tracing failure the first time only.

    Tracing failures are swallowed so they cannot break the agent, but
    swallowing them silently once hid a real API mismatch (the SDK renamed
    start_span to start_as_current_observation) and tool spans went missing
    without a word. One warning per failure kind is the compromise.
    """
    key = f"{what}:{type(exc).__name__}"
    if key not in _WARNED:
        _WARNED.add(key)
        logger.warning("Langfuse %s failed (%s: %s); continuing untraced", what, type(exc).__name__, exc)


def flush() -> None:
    """Flush buffered traces. Called before a process exits so a CLI run's
    trace is actually in Langfuse by the time the demo switches to the UI."""
    client = get_client()
    if client is not None:
        try:
            client.flush()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Langfuse flush failed (%s)", exc)
