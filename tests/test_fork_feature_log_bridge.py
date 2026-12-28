import asyncio
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from emrg.fork import feature_log
from emrg.fork.instance import Runtime
from emrg.fork.owner import OwnerTool, turn
from emrg.fork.trees import git
from tests.test_fork_initiative_runtime import runtime


def test_native_feature_log_rejects_stale_mark_and_model_access(runtime):
    native = dict(op="feature_log", desktop=True, window_generation=1, generation=1)
    cid = runtime.cards.create("order", "base", "Pending fixture", state="review")
    reply = runtime.handle(dict(native, action="list"))
    assert reply["status"] == "ok"
    entry, = reply["local"]
    assert entry["id"] == f"card:{cid}"
    assert not entry["shortlisted"]
    mark = dict(native, action="shortlist", id=entry["id"], selected=True)
    assert runtime.handle(dict(mark, generation=2))["status"] == "stale"
    assert runtime.handle(dict(mark, window_generation=2))["status"] == "stale"
    assert runtime.handle(dict(mark, desktop=False))["status"] == "denied"
    assert runtime.handle(dict(native, action="list"))["local"][0]["shortlisted"] is False
    assert runtime.handle(mark)["local"][0]["shortlisted"] is True
    assert runtime.handle(dict(native, action="list"))["local"][0]["shortlisted"] is True
    token = runtime.activity.enter("chat")
    runtime.activity.drain()
    assert runtime.handle(dict(mark, selected=False))["status"] == "busy"
    runtime.activity.leave(token)
    runtime.activity.resume()

    tool = OwnerTool(runtime, runtime.rules)
    assert runtime.control.dispatch("model", mark) == {"status": "denied"}
    token = turn.set(object())
    try:
        result = asyncio.run(tool.execute(dict(mark, action="feature_log")))
        assert result.error and result.content == "Expected an EMRG proposal"
    finally:
        turn.reset(token)


@pytest.mark.parametrize("source", (True, False), ids=("source", "prepared"))
def test_catalog_from_active_git_object_in_disposable_install(tmp_path, source, monkeypatch):
    repo = Path(feature_log.__file__).resolve().parents[2]
    commit = git(repo, "rev-parse", "HEAD")
    (tmp_path / "install.json").write_text(json.dumps({
        "format": 1, "repo": str(repo), "initial": commit, "source": source,
    }), encoding="utf-8")
    controller = Runtime(tmp_path, 1)
    native = dict(op="feature_log", desktop=True, window_generation=1, generation=1)
    try:
        # Compare with the real immutable object at the normal catalog path. This
        # also covers an untracked catalog in an otherwise usable development tree.
        args = ("--no-lazy-fetch", "cat-file", "blob", f"{commit}:docs/fork-features.json")
        try:
            committed = json.loads(git(repo, *args))
        except subprocess.CalledProcessError:
            committed = None
        reply = controller.handle(dict(native, action="list"))
        assert reply["status"] == "ok"
        if committed is None:
            assert reply["catalog_version"] is None and reply["catalog"] == []
        else:
            assert [entry["id"] for entry in reply["catalog"]] == [
                f"catalog:{item['id']}" for item in committed["features"]
            ]

        # Exercise the shipped and preview path on a synthetic committed public catalog.
        text = {lang: dict(title=f"Committed {lang}", summary="Public summary", verify="Public test")
                for lang in ("ru", "en", "zh")}
        def git_fixture(root, *actual):
            assert root == repo and actual == args
            return json.dumps(dict(version=1, features=[
                dict(id="fixture", origin="fork", area="core", text=text),
            ]))
        monkeypatch.setattr(feature_log, "git", git_fixture)
        item, = controller.handle(dict(native, action="list"))["catalog"]
        assert item["status"] == "shipped" and item["draft_revision"] == commit
        pinned = dict(native, action="draft", id=item["id"], lang="ru", expected_revision=commit)
        assert controller.handle(pinned)["draft"].startswith("Committed ru\n")
        assert controller.handle(dict(pinned, expected_revision="0" * 40)) == {"status": "stale"}
    finally:
        controller.db.close()


def test_persona_disable_cannot_apply_a_hidden_retriever_change(runtime):
    native = dict(op="persona", desktop=True, window_generation=1)
    status = runtime.handle(dict(native, action="status"))
    request = dict(native, topic="knowledge", action="configure", enabled=False,
                   expected_generation=status["knowledge"]["generation"], rid="disable")
    assert runtime.handle(dict(request, retriever="cosine"))["status"] == "stale"
    assert runtime.handle(dict(native, action="status"))["knowledge"]["retriever"] == "terms"
    assert runtime.handle(request)["status"] == "ok"


def test_original_window_dispatch_and_native_persona_confirmation(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the native bridge harness")
    script = Path(__file__).resolve().parents[1] / "emrg/gui/fork-main.js"
    result = subprocess.run([node, "-", str(script), str(tmp_path)], input=r"""
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const [file, root] = process.argv.slice(2)
const {guardWindow, usesRussian} = require(path.join(path.dirname(file), 'fork-client.js'))
let invoke, prompt, answer = 0, generation = 1, onDialog = () => {}
let latestHistoryScope = 'document-snapshot'
const writes = []
const frame = {url: ''}
const win = {webContents: {mainFrame: frame}}
const request = async (op, payload, rid) => {
  if (op === 'badge') return {status: 'ok', generation}
  if (!payload.desktop || payload.window_generation !== generation) return {status:'stale'}
  if (op === 'feature_log') return {status: 'ok', received: payload.generation}
  if (op !== 'persona') throw Error('Unexpected operation')
  if (payload.action === 'status') return {status:'ok', project:false,
    settings:{enabled:false, self_edit:false, generation:'settings-revision'},
    recipient:{provider:'fixture', model:'model', kind:'http', binding:'opaque-binding'},
    knowledge:{status:'ok', generation:'knowledge-revision', store:'json', enabled:true, retriever:'terms'}}
  if (payload.action === 'get') return {status:'ok', snapshot:'document-snapshot',
    document:{revision:'document-revision', text:'Current sample'}}
  if (payload.action === 'history') {
    assert.equal(payload.expected_snapshot, 'document-snapshot')
    return {status:'ok', snapshot:latestHistoryScope, entry:{text:'Prior sample\u202e'}}
  }
  writes.push({payload, rid})
  return {status:'ok'}
}
const electron = {
  app: {setPath() {}, commandLine:{appendSwitch() {}}, getLocale: () => 'en-US'},
  ipcMain: {handle(channel, handler) { assert.equal(channel, 'liflex'); invoke = handler }},
  session: {defaultSession:{setPermissionRequestHandler() {}, webRequest:{onBeforeRequest() {}}}},
  nativeTheme: {},
  dialog: {async showMessageBox(_win, settings) { prompt = settings; onDialog(); return {response:answer} }},
}
const moduleStub = {exports:{}}
vm.runInNewContext(fs.readFileSync(file, 'utf8'), {
  module: moduleStub, __dirname:path.dirname(file), process:{argv:['node',root], env:{}},
  require(name) {
    if (name === 'electron') return electron
    if (name === './fork-client') return {connect:() => request, guardWindow, usesRussian}
    if (name === './main.js') return {}
    if (name === 'node:fs') return {
      existsSync: file => file === path.join(root, 'install.json'), mkdirSync() {},
      readFileSync: file => file.endsWith('install.json') ? '{}' : '{"lang":"en"}',
    }
    return require(name)
  },
}, {filename:file})

;(async () => {
  const bridge = moduleStub.exports
  frame.url = bridge.page
  await bridge.prepare(() => win)
  const event = {senderFrame:frame}
  await invoke(event, 'badge', {})
  const log = await invoke(event, 'feature_log', {action:'list', generation:1})
  assert.equal(log.received, 1)
  assert.equal((await invoke({senderFrame:{url:bridge.page}}, 'feature_log', {action:'list'})).status, 'denied')

  const payload = {action:'configure', topic:'knowledge', enabled:false, retriever:'cosine',
    expected_generation:'knowledge-revision'}
  assert.equal((await invoke(event, 'persona', payload, 'mixed')).status, 'cancelled')
  assert.equal(prompt.defaultId, 0)
  assert.equal(prompt.cancelId, 0)
  assert.match(prompt.detail, /Model access to knowledge\s+on → off/)
  assert.match(prompt.detail, /Knowledge search\s+terms → cosine/)
  assert.doesNotMatch(prompt.detail, /knowledge-revision|expected_generation/)
  assert.equal(writes.length, 0)
  answer = 1
  assert.equal((await invoke(event, 'persona', payload, 'mixed-confirmed')).status, 'ok')
  assert.equal(writes[0].payload.decision_generation, 1)
  assert.equal(writes[0].payload.expected_generation, payload.expected_generation)

  const revert = {action:'revert', document:'USER', target_revision:'older-revision',
    expected_revision:'document-revision', expected_snapshot:'document-snapshot'}
  latestHistoryScope = 'rebound'
  assert.equal((await invoke(event, 'persona', revert, 'wrong-scope')).status, 'stale')
  assert.equal(writes.length, 1)
  latestHistoryScope = 'document-snapshot'
  assert.equal((await invoke(event, 'persona', revert, 'same-scope')).status, 'ok')
  assert.match(prompt.detail, /Current sample[\s\S]+Prior sample/)
  assert.match(prompt.detail, /\\u202e/)
  assert.doesNotMatch(prompt.detail, /\u202e/)
  assert.doesNotMatch(prompt.detail, /older-revision|document-snapshot/)
  assert.equal(writes[1].payload.expected_snapshot, revert.expected_snapshot)

  const configure = {action:'configure', enabled:true, self_edit:true,
    expected_generation:'settings-revision', recipient:{provider:'fixture', model:'model',
      kind:'http', binding:'opaque-binding'}}
  const knowledge = {...payload, enabled:true, recipient:configure.recipient,
    expected_persona_generation:'settings-revision'}
  assert.equal((await invoke(event, 'persona', {...knowledge, expected_persona_generation:'stale'}, 'old-grant')).status, 'stale')
  assert.equal((await invoke(event, 'persona', knowledge, 'knowledge-grant')).status, 'ok')
  assert.match(prompt.detail, /Model · fixture \/ model/)
  assert.doesNotMatch(prompt.detail, /opaque-binding|settings-revision/)
  onDialog = () => { generation++ }
  assert.equal((await invoke(event, 'persona', configure, 'late')).status, 'stale')
  assert.match(prompt.detail, /Model · fixture \/ model/)
  assert.match(prompt.detail, /Your messages from private turns stay in chat history.*different model/)
  assert.match(prompt.detail, /private reply stays in the original window.*excluded from chat history/)
  assert.doesNotMatch(prompt.detail, /opaque-binding|settings-revision/)
  assert.equal(writes.length, 3)
})().catch(error => { console.error(error); process.exitCode = 1 })
""", cwd=tmp_path, encoding="utf-8", capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
