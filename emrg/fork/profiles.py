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
        self.revision = 0
        self._configuration_revision = 0
        self._choice_revisions: dict[str, int] = {}
        db.executescript("""
        CREATE TABLE IF NOT EXISTS providers(id TEXT PRIMARY KEY, body TEXT, key_ref TEXT);
        CREATE TABLE IF NOT EXISTS choices(scope TEXT PRIMARY KEY, provider TEXT, model TEXT);
        CREATE TABLE IF NOT EXISTS choice_efforts(scope TEXT PRIMARY KEY, effort TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS reset_effort AFTER INSERT ON choices
          BEGIN DELETE FROM choice_efforts WHERE scope=NEW.scope; END;
        CREATE TRIGGER IF NOT EXISTS clear_effort AFTER DELETE ON choices
          BEGIN DELETE FROM choice_efforts WHERE scope=OLD.scope; END;
        """)
        # A previous release can rewrite a profile without the capability list.
        # Keep its model choices, dropping only unverifiable overrides.
        with write(db):
            for row in db.execute("SELECT scope,model,effort,body FROM choice_efforts "
                                  "JOIN choices USING(scope) JOIN providers ON providers.id=choices.provider").fetchall():
                if not self.supports(json.loads(row["body"]), row["model"], row["effort"]):
                    db.execute("DELETE FROM choice_efforts WHERE scope=?", (row["scope"],))

    @staticmethod
    def supports(profile: Record, model: str, effort: str) -> bool:
        levels = profile.get("efforts", {}).get(model)
        return (profile.get("kind") == "codex" and model in profile["models"] and
                isinstance(levels, list) and (effort == "default" or effort in levels))

    def _changed(self, scope: str | None = None) -> None:
        self.revision += 1
        if scope is None:
            self._configuration_revision = self.revision
        else:
            self._choice_revisions[scope] = self.revision

    def route_revision(self, scope: str) -> tuple[int, int, int | None]:
        # A local revision survives clearing its selection, so reverting to the
        # default cannot revive an earlier grant or a private reply.
        if scope.startswith("chat/"):
            explicit = self.db.execute("SELECT 1 FROM choices WHERE scope=?", (scope,)).fetchone()
            return (self._configuration_revision, self._choice_revisions.get(scope, 0),
                    None if explicit else self._choice_revisions.get("default", 0))
        return self._configuration_revision, 0, self._choice_revisions.get(scope, 0)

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
        self._changed()
        return pid

    def revoke_codex_delegation(self, pid: str) -> bool:
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (component(pid),)).fetchone()
            body = json.loads(row["body"]) if row else {}
            if body.get("kind") != "codex":
                return False
            body["delegation"] = False
            self.db.execute("UPDATE providers SET body=? WHERE id=?", (json.dumps(body), pid))
        self._changed()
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
                    efforts={m: catalog[m] for m in models},
                    delegation=provider.get("delegation") is True)
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (pid,)).fetchone()
            if row:
                old = json.loads(row["body"])
                if old.get("kind") != "codex" or old.get("account") != identity:
                    raise CodexError("codex_account")
                used = self.db.execute("SELECT model,effort FROM choices LEFT JOIN choice_efforts "
                                       "USING(scope) WHERE provider=?", (pid,))
                if any(model not in models or (level not in (None, "default") and level not in catalog[model])
                       for model, level in used):
                    raise CodexError("codex_in_use")
            self.db.execute("INSERT OR REPLACE INTO providers VALUES(?,?,?)",
                            (pid, json.dumps(body), ""))
        self._changed()
        return pid

    def list_public(self) -> list[Record]:
        result = []
        for row in self.db.execute("SELECT * FROM providers ORDER BY id"):
            body = json.loads(row["body"])
            body.pop("account", None)
            result.append(dict(body, has_key=bool(row["key_ref"])))
        return result

    def choices(self, sid: str | None = None) -> list[Record]:
        query = "SELECT scope,provider,model,effort FROM choices LEFT JOIN choice_efforts USING(scope)"
        rows = (self.db.execute(query) if sid is None else
                self.db.execute(query + " WHERE scope IN ('default',?)", ("chat/" + sid,)))
        return [dict(scope=s, provider=p, model=m, **({"effort": e} if e else {})) for s,p,m,e in rows]

    def model_state(self, sid: str) -> Record:
        fields = ("id", "kind", "models", "effort", "efforts", "vision")
        return dict(status="ok", choices=self.choices(sid),
                    providers=[{k:p[k] for k in fields if k in p} for p in self.list_public()])

    def select(self, scope: str, provider: str, model: str, effort: str = "") -> None:
        if scope not in ("background", "default") and not scope.startswith("chat/"):
            raise ValueError("Invalid model scope")
        with write(self.db):
            row = self.db.execute("SELECT body FROM providers WHERE id=?", (provider,)).fetchone()
            if not row or model not in json.loads(row[0])["models"]:
                raise ValueError("Unknown provider or model")
            profile = json.loads(row[0])
            if effort != "" and not self.supports(profile, model, effort):
                raise ValueError("Unsupported reasoning effort")
            self.db.execute("INSERT OR REPLACE INTO choices VALUES(?,?,?)", (scope, provider, model))
            if effort:
                self.db.execute("INSERT INTO choice_efforts VALUES(?,?)", (scope, effort))

        self._changed(scope)

    def clear(self, scope: str) -> None:
        if scope != "background" and not scope.startswith("chat/"):
            raise ValueError("Cannot clear this model scope")
        with write(self.db):
            self.db.execute("DELETE FROM choices WHERE scope=?", (scope,))

        self._changed(scope)

    def choice(self, scope: str) -> Record:
        row = self.db.execute("SELECT c.model,p.body,p.key_ref,e.effort FROM choices c LEFT JOIN providers p "
                              "ON p.id=c.provider LEFT JOIN choice_efforts e ON e.scope=c.scope WHERE c.scope=?", (scope,)).fetchone()
        if not row and scope.startswith("chat/"):
            return self.choice("default")
        if not row or not row["body"] or row["model"] not in json.loads(row["body"])["models"]:
            raise ValueError("needs_model")
        choice = dict(json.loads(row["body"]), model=row["model"], key_ref=row["key_ref"])
        if row["effort"] and self.supports(choice, row["model"], row["effort"]):
            choice["provider_effort"] = choice.get("effort", "default")
            choice["effort"] = row["effort"]
        return choice
