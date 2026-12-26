"""The active runtime never imports a profile from another installation."""
import json
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from .journal import write
from .secrets import Vault
from .state import Record, component


class Profiles:
    def __init__(self, db: sqlite3.Connection, vault: Vault):
        self.db = db
        self.vault = vault
        db.executescript("""
        CREATE TABLE IF NOT EXISTS providers(id TEXT PRIMARY KEY, body TEXT, key_ref TEXT);
        CREATE TABLE IF NOT EXISTS choices(scope TEXT PRIMARY KEY, provider TEXT, model TEXT);
        """)

    def save(self, provider: Record, secret: str | None) -> str:
        pid = component(provider["id"])
        if provider.get("kind", "http") != "http":
            raise ValueError("Expected HTTP provider")
        url = provider["url"].strip().rstrip("/")
        parts = urlsplit(url)
        if (not parts.hostname or parts.username is not None or parts.query or parts.fragment
                or "\\" in url or any(c.isspace() for c in url)
                or not (parts.scheme == "https" or (parts.scheme == "http" and
                        parts.hostname in ("localhost", "127.0.0.1", "::1")))):
            raise ValueError("Use HTTPS or a local endpoint without credentials")
        models = provider["models"]
        if not isinstance(models, list) or not models or any(
                not isinstance(m, str) or not m.strip() for m in models):
            raise ValueError("Missing models")
        body = dict(id=pid, url=url, models=models,
                    context_window=int(provider.get("context_window", 131072)),
                    delegation=provider.get("delegation") is True,
                    vision=bool(provider.get("vision", False)))
        if body["context_window"] <= 0:
            raise ValueError("Invalid context limit")
        with write(self.db):
            row = self.db.execute("SELECT * FROM providers WHERE id=?", (pid,)).fetchone()
            if row and json.loads(row["body"]).get("kind", "http") != "http":
                raise ValueError("Provider type cannot change")
            ref = row["key_ref"] if row else ""
            if row and json.loads(row["body"])["url"] != url and body["delegation"]:
                if (provider.get("delegation_url") or "").strip().rstrip("/") != url:
                    raise ValueError("Confirm delegation for the new endpoint")
            if secret is None and ref and json.loads(row["body"])["url"] != url:
                raise ValueError("Confirm a new key or explicitly choose no key")
            if secret is not None:
                ref = uuid4().hex if secret else ""
                if ref:
                    self.vault.put(ref, secret)
            self.db.execute("INSERT OR REPLACE INTO providers VALUES(?,?,?)",
                            (pid, json.dumps(body), ref))
        return pid

    def revoke_codex_delegation(self, pid: str) -> bool:
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (component(pid),)).fetchone()
            body = json.loads(row["body"]) if row else {}
            if body.get("kind") != "codex":
                return False
            body["delegation"] = False
            self.db.execute("UPDATE providers SET body=? WHERE id=?", (json.dumps(body), pid))
            return True

    def save_codex(self, provider: Record, identity: str, catalog: dict) -> str:
        from .codex_rpc import CodexError
        pid = component(provider["id"])
        models = provider["models"]
        effort = provider.get("effort", "default")
        if (not isinstance(models, list) or not models or len(set(models)) != len(models)
                or not identity or any(m not in catalog or
                    (effort != "default" and effort not in catalog[m]) for m in models)):
            raise CodexError("codex_failed")
        body = dict(id=pid, kind="codex", models=models, url="", context_window=131072,
                    vision=False, account=identity, effort=effort,
                    delegation=provider.get("delegation") is True)
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (pid,)).fetchone()
            if row:
                old = json.loads(row["body"])
                if old.get("kind") != "codex" or old.get("account") != identity:
                    raise CodexError("codex_account")
                used = self.db.execute("SELECT model FROM choices WHERE provider=?", (pid,))
                if any(choice["model"] not in models for choice in used):
                    raise CodexError("codex_in_use")
            self.db.execute("INSERT OR REPLACE INTO providers VALUES(?,?,?)",
                            (pid, json.dumps(body), ""))
        return pid

    def list_public(self) -> list[Record]:
        result = []
        for row in self.db.execute("SELECT * FROM providers ORDER BY id"):
            body = json.loads(row["body"])
            body.pop("account", None)
            result.append(dict(body, has_key=bool(row["key_ref"])))
        return result

    def select(self, scope: str, provider: str, model: str) -> None:
        if scope not in ("background", "default") and not scope.startswith("chat/"):
            raise ValueError("Invalid model scope")
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (provider,)).fetchone()
            if not row or model not in json.loads(row[0])["models"]:
                raise ValueError("Unknown provider or model")
            self.db.execute("INSERT OR REPLACE INTO choices VALUES(?,?,?)", (scope, provider, model))

    def clear(self, scope: str) -> None:
        if scope != "background" and not scope.startswith("chat/"):
            raise ValueError("Cannot clear this model scope")
        with write(self.db):
            self.db.execute("DELETE FROM choices WHERE scope=?", (scope,))

    def choice(self, scope: str) -> Record:
        row = self.db.execute("SELECT c.model,p.body,p.key_ref FROM choices c LEFT JOIN providers p "
                              "ON p.id=c.provider WHERE scope=?", (scope,)).fetchone()
        if not row and scope.startswith("chat/"):
            return self.choice("default")
        if not row or not row["body"] or row["model"] not in json.loads(row["body"])["models"]:
            raise ValueError("needs_model")
        return dict(json.loads(row["body"]), model=row["model"], key_ref=row["key_ref"])
