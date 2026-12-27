"""Controller checks shared by the diagnostic investigation phases."""

import ast
import asyncio
from collections import Counter
import contextlib
import io
import tokenize

from .bundles import fingerprint
from .initiative_cases import NOTES
from .initiative_models import Hold
from .laboratory import card_policy


_PURE_NODES = (
    ast.If, ast.Return, ast.Assign, ast.Expr, ast.Pass, ast.IfExp, ast.BoolOp, ast.And, ast.Or,
    ast.UnaryOp, ast.Not, ast.Compare, ast.Eq, ast.NotEq, ast.Is, ast.IsNot, ast.In, ast.NotIn,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.Tuple, ast.Call, ast.Attribute, ast.Subscript, ast.Starred,
)
_ATOMIC_NODES = (ast.Call, ast.Attribute, ast.Subscript)
_PUBLIC_LITERALS = {
    "note_id", "state", "version", "project", "source", "text", "sid", "message", "fingerprint", "token",
    "open", "clarify", "deferred", "prioritized", "cancelled", "forbidden", "pending", "deleted", "missing",
    "put", "SELECT * FROM queue.notes WHERE id = ?", "UPDATE receipts SET state = ? WHERE token = ?",
    None, 1, True, False,
}
_PUBLIC_NAMES = {
    "def", "_reconcile", "self", "db", "receipt", "number", "state", "if", "in", "return", "row",
    "execute", "fetchone", "is", "None", "or", "not", "payload", "_sign", "_seal", "resolved",
    "elif", "_verified", "and", "else", "True", "False", "pass",
}


def _method(source):
    module = ast.parse(source)
    owners = [node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "Notes"]
    if len(owners) != 1:
        raise ValueError("Notes class does not match the diagnostic")
    methods = [node for node in owners[0].body if isinstance(node, ast.FunctionDef) and node.name == "_reconcile"]
    if len(methods) != 1 or methods[0].decorator_list:
        raise ValueError("Reconcile method does not match the diagnostic")
    return methods[0]


def _parts(source, node):
    lines = source.splitlines(keepends=True)
    first, last = node.lineno - 1, node.end_lineno
    return "".join(lines[:first]), "".join(lines[first:last]), "".join(lines[last:])


def public_reconcile(source):
    method = _method(source)
    snippet = _parts(source, method)[1]
    if (len(snippet.encode("utf-8")) > 4000
            or any(node.value not in _PUBLIC_LITERALS for node in ast.walk(method)
                   if isinstance(node, ast.Constant))
            or any(token.type == tokenize.COMMENT or (token.type == tokenize.NAME and token.string not in _PUBLIC_NAMES)
                   for token in tokenize.generate_tokens(io.StringIO(snippet).readline))):
        raise ValueError("Unverified diagnostic snippet")
    return snippet


def restore_edits(value, original):
    """Validate the model's cumulative patch before giving any action to Lab."""
    if value.keys() != {"edits"} or not isinstance(value["edits"], list) or len(value["edits"]) > 4:
        raise ValueError("Invalid edit envelope")
    actions = []
    source = original
    before, _, after = _parts(original, _method(original))
    allowed = public_reconcile(original)
    for edit in value["edits"]:
        if (not isinstance(edit, dict) or edit.keys() != {"path", "old", "new"}
                or edit["path"] != NOTES or any(not isinstance(edit[key], str) for key in ("old", "new"))
                or not edit["old"] or edit["old"] == edit["new"]
                or len(edit["new"].encode("utf-8")) > 4000 or "\0" in edit["new"]):
            raise ValueError("Invalid replacement")
        old, new = edit["old"], edit["new"]
        if allowed.count(old) != 1 or source.count(old) != 1:
            raise ValueError("Replacement is outside the visible reconciliation method or ambiguous")
        allowed = allowed.replace(old, new, 1)
        source = before + allowed + after
        actions.append({"op": "replace", **edit})
    if actions:
        _verify_restore_effects(original, source)
    return actions, source


def _verify_restore_effects(original, candidate):
    before, after = _method(original), _method(candidate)
    original_prefix, _, original_suffix = _parts(original, before)
    prefix, _, suffix = _parts(candidate, after)
    if ((prefix, suffix) != (original_prefix, original_suffix)
            or ast.dump(before.args) != ast.dump(after.args)
            or ast.dump(before.returns or ast.Constant(None)) != ast.dump(after.returns or ast.Constant(None))):
        raise ValueError("Candidate changes the evaluator's source boundary")
    public_reconcile(candidate)
    compile(candidate, NOTES, "exec")

    original_nodes = [sub for statement in before.body for sub in ast.walk(statement)]
    candidate_nodes = [sub for statement in after.body for sub in ast.walk(statement)]
    existing_atomic = {ast.dump(node) for node in original_nodes if isinstance(node, _ATOMIC_NODES)}
    names = {node.id for node in original_nodes if isinstance(node, ast.Name)}
    if any(not isinstance(node, _PURE_NODES)
           or (isinstance(node, _ATOMIC_NODES) and ast.dump(node) not in existing_atomic)
           or (isinstance(node, ast.Name) and node.id not in names) for node in candidate_nodes):
        raise ValueError("Candidate adds behavior outside receipt-state selection")

    def effects(nodes):
        # All existing effect statements and writes to non-selection variables
        # must retain their exact syntax and counts.
        return Counter(ast.dump(node) for node in nodes if isinstance(node, ast.Expr) or (
            isinstance(node, ast.Assign)
            and not (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                     and node.targets[0].id == "resolved")))

    if effects(original_nodes) != effects(candidate_nodes):
        raise ValueError("Candidate changes the durable receipt operations")
    # A model cannot add a second database write in an expression or promote a
    # verification check to a SQL statement. Counters include nested call sites.
    calls = Counter(ast.dump(node) for node in original_nodes if isinstance(node, ast.Call))
    if Counter(ast.dump(node) for node in candidate_nodes if isinstance(node, ast.Call)) - calls:
        raise ValueError("Candidate adds a call site")


def decision_policy(cards):
    policy = card_policy(card for card in cards if card["source"] != "initiative")
    rejected = {fingerprint(card["changes"]) for card in cards
                if card["source"] == "initiative" and card["state"] in {"rejected", "rolled_back"}
                and card.get("changes")}
    return policy, rejected


class Trial:
    """Keep the authority, module and card-policy fence outside worker threads."""

    def __init__(self, runtime, job):
        self.runtime, self.job = runtime, job
        self.queue = runtime.initiatives
        self.policies, self.rejected = decision_policy(runtime.cards.all())
        self.modules = fingerprint(runtime.modules.active())
        self.base = runtime.journal.current()["bundle"]

    def current(self):
        if not self.runtime.initiative_current(self.job):
            raise Hold("reconcile", "stale_job")
        if self.runtime.journal.current()["bundle"] != self.base:
            raise Hold("reconcile", "active_revision_changed")
        if fingerprint(self.runtime.modules.active()) != self.modules:
            raise Hold("reconcile", "modules_changed")
        if decision_policy(self.runtime.cards.all()) != (self.policies, self.rejected):
            raise Hold("reconcile", "owner_exclusions_changed")

    def checkpoint(self, **progress):
        self.current()
        updated = {**self.job["progress"], **progress}
        if not self.queue.checkpoint(self.job, updated):
            raise Hold("reconcile", "checkpoint_not_current")

    async def lab(self, action, *args, **kwargs):
        self.current()
        task = asyncio.create_task(asyncio.to_thread(action, self.job, *args, **kwargs))
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            # The isolated runner owns a fixed timeout and process-tree cleanup.
            # Wait for cleanup before another investigator can reuse the lab.
            with contextlib.suppress(Exception):
                await asyncio.shield(task)
            raise
        self.current()
        return result
