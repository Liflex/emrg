"""Native EMRG timers for owner-authored local tasks, without the upstream Git worker."""
from datetime import datetime
from pathlib import Path

from emrg.protocol import EvolutionLog, TaskRequest
from emrg.server.scheduler import TaskHandler, TaskScheduler, _read_custom_template, _custom_templates
from emrg.session import generate_session_id, is_safe_session_id
from .routes import resolve


class LocalHandler(TaskHandler):
    def __init__(self, desktop, **kwargs):
        self.desktop = desktop
        super().__init__(**kwargs)

    async def _condition_wake(self):
        # Original condition probes can launch external CLIs.
        return False, []

    async def _write_final_summary(self):
        return None

    async def _run_evolution_cycle(self):
        server = self.desktop
        runtime = server.runtime
        if runtime.activity.draining:
            return "draining"
        kind = self._task.get("type")
        if kind not in _custom_templates() or not is_safe_session_id(self.name):
            return "unsupported"
        prompt = _read_custom_template(kind)
        cwd = Path(self.agent_path)
        if not prompt or not cwd.is_absolute() or not cwd.is_dir():
            return "missing project or template"
        try:
            route = resolve(runtime.profiles, "background")
        except ValueError:
            runtime.errors.append("Для фоновых задач выберите модель самоулучшения.")
            return "needs_model"
        # Task names can coincide with real chat IDs. Never resume a chat here.
        sid = generate_session_id(cwd)
        session = server._get_or_create_session(sid, cwd)
        req = TaskRequest(session_id=sid, cwd=str(cwd), prompt=prompt,
                          sandbox="read-only", tools=["read", "glob", "grep"])
        await server._start_turn(session, req, scheduled_route=route)
        entry = EvolutionLog(timestamp=datetime.now().isoformat(), trigger=self.name,
                             work=server._last_assistant_text(session)[:800])
        self.evolutions.append(entry)
        self._append_task_run(entry)
        return "done"


class LocalScheduler(TaskScheduler):
    def __init__(self, desktop):
        super().__init__(desktop.identity)
        self.desktop = desktop

    def _ensure_emrg_agent_entry(self):
        self.desktop._register_agent(self.desktop.runtime.repo)

    def _new_handler(self, name):
        return LocalHandler(self.desktop, name=name, identity=self.identity)

    def list_templates(self):
        return [row for row in super().list_templates() if not row["builtin"]]

    def task_create(self, **fields):
        if fields.get("task_type") not in _custom_templates() or fields.get("when"):
            return False, "Choose a local task template and an interval. Use Changes for evolution."
        return super().task_create(**fields)

    def task_update(self, name, **fields):
        if fields.get("when") or fields.get("task_type") and fields["task_type"] not in _custom_templates():
            return False, "Choose a local task template and an interval."
        return super().task_update(name, **fields)
