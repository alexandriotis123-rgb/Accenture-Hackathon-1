"""Runtime configuration, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _csv(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # Azure OpenAI
    azure_api_key: str = ""
    azure_endpoint: str = ""
    azure_api_version: str = ""
    azure_deployment: str = ""

    # Langfuse
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"

    # Workflow
    max_attempts: int = 2
    high_risk_actions: tuple[str, ...] = (
        "restart_service",
        "failover_database",
        "rotate_signing_key",
        "scale_connection_pool",
    )
    checkpoint_db: str = "checkpoints.sqlite"

    # Fault injection (FR15 demonstration)
    fault_inject_tools: list[str] = field(default_factory=list)

    @property
    def azure_configured(self) -> bool:
        return bool(
            self.azure_api_key
            and self.azure_endpoint
            and self.azure_deployment
            and self.azure_api_version
        )

    @property
    def langfuse_configured(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        azure_api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
        # `OPENAI_API_VERSION` is the name the openai/langchain SDKs read
        # natively, and it is what the Azure portal snippets use, so accept
        # either rather than silently falling back to the offline reasoner.
        azure_api_version=os.getenv("AZURE_OPENAI_API_VERSION")
        or os.getenv("OPENAI_API_VERSION", ""),
        azure_deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", ""),
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", ""),
        langfuse_host=os.getenv("LANGFUSE_BASE_URL", "http://localhost:3000"),
        max_attempts=int(os.getenv("MAX_REMEDIATION_ATTEMPTS", "2")),
        checkpoint_db=os.getenv("CHECKPOINT_DB", "checkpoints.sqlite"),
        fault_inject_tools=_csv("FAULT_INJECT_TOOLS"),
    )
