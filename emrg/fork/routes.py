"""One immutable model binding per turn, including auxiliary calls."""
from dataclasses import dataclass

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

    def client(self, profiles: Profiles) -> LlmClient:
        key = profiles.vault.get(self.key_ref) if self.key_ref else ""
        client = LocalClient(LlmConfig(base_url=self.url, api_key=key, model=self.model,
                                     context_window=self.context_window, vision=self.vision))
        client._client = httpx.AsyncClient(timeout=120, trust_env=False, follow_redirects=False)
        return client


def resolve(profiles: Profiles, scope: str, parent: Route | None = None) -> Route:
    if parent is not None:
        return parent
    row = profiles.choice(scope)
    return Route(row["id"], row["model"], row["url"], row["key_ref"],
                 row["context_window"], row["vision"], tuple(row["models"]))
