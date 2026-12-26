"""One immutable model binding per turn, including auxiliary calls."""
from dataclasses import dataclass, replace
import json

import httpx

from emrg.config import LlmConfig
from emrg.server.llm import LlmClient
from .profiles import Profiles


class LocalClient(LlmClient):
    def _headers(self) -> dict:
        headers = super()._headers()
        if not self.config.api_key:
            headers.pop("Authorization", None)
        return headers


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    url: str
    key_ref: str
    context_window: int
    vision: bool
    models: tuple[str, ...] = ()
    kind: str = "http"
    effort: str = "default"
    account: str = ""
    provider_effort: str = "default"

    def for_model(self, model: str) -> "Route":
        if model == self.model:
            return self
        if model not in self.models:
            raise ValueError("Unknown delegated model")
        return replace(self, model=model, effort=self.provider_effort)

    def client(self, profiles: Profiles) -> LlmClient:
        if self.kind == "codex":
            from .codex_client import CodexClient
            return CodexClient(self)
        if self.kind != "http":
            raise ValueError("Unsupported provider")
        key = profiles.vault.get(self.key_ref) if self.key_ref else ""
        client = LocalClient(LlmConfig(base_url=self.url, api_key=key, model=self.model,
                                     context_window=self.context_window, vision=self.vision))
        client._client = httpx.AsyncClient(timeout=120, trust_env=False, follow_redirects=False)
        return client


def resolve(profiles: Profiles, scope: str, parent: Route | None = None) -> Route:
    if parent is not None:
        return parent
    row = profiles.choice(scope)
    return _route(row, row["model"], row["key_ref"])


def _route(config, model, key_ref):
    return Route(config["id"], model, config["url"], key_ref,
                 config["context_window"], config["vision"], tuple(config["models"]),
                 config.get("kind", "http"), config.get("effort", "default"), config.get("account", ""),
                 config.get("provider_effort", config.get("effort", "default")))


def delegation_pool(profiles: Profiles, parent: Route) -> dict[str, Route]:
    """Freeze allowed endpoints for this turn. Never export keys or addresses."""
    pool = {f"{parent.provider} / {model}": parent.for_model(model) for model in parent.models}
    for row in profiles.db.execute("SELECT id,body,key_ref FROM providers"):
        if row["id"] == parent.provider:
            continue
        config = json.loads(row["body"])
        if not config.get("delegation"):
            continue
        for model in config["models"]:
            pool[f"{row['id']} / {model}"] = _route(config, model, row["key_ref"])
    return pool
