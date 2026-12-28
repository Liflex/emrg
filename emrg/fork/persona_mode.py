"""Display-only Persona admission summary for the native composer."""
import sqlite3

from .persona_context import _fingerprint


def composer_persona_status(center, sid):
    try:
        if sid is not None and (not isinstance(sid, str) or not sid):
            return dict(status="invalid")
        settings = center.persona.composer_settings()
        if settings["status"] != "ok":
            return dict(status="blocked")
        if settings["enabled"] is False:
            return dict(status="ok", active=False)
        if sid is None:
            return dict(status="unconfirmed")
        project = center.project(sid)
        try:
            route = center.route(sid)
        except ValueError:
            return dict(status="unconfirmed")
        for key, scope in ((project, "project"), (None, "installation")):
            if _fingerprint(route, key) == settings["route_fingerprint"]:
                return dict(status="ok", active=True, scope=scope,
                            recipient=dict(provider=route.provider, model=route.model))
        return dict(status="ok", active=False)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
        return dict(status="blocked")
