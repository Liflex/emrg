"use strict";

const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { ApprovalRoute, isSessionId } = require("../daemon_client");
const { frameSessionId } = require("../frame-route");

const source = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");

function harness() {
  const frames = [];
  const sent = [];
  const webContents = { mainFrame: {}, send: (_, frame) => frames.push(frame) };
  const win = { webContents, isDestroyed: () => false };
  let onOpen;
  let respond;
  let active;
  let sockets = 0;
  const scope = {
    win, connManager: null, personal: true, app: {}, logger: console,
    approvals: ApprovalRoute && new ApprovalRoute(),
    validateSessionId: isSessionId, desktopMessage: text => text, frameSessionId,
    scheduleReconnect() {},
    requireConn: () => active,
    ConnManager: class {
      onOpen(hook) { onOpen = hook; }
      onRecovered() {}
    },
    ipcMain: { handle(_, handler) { respond = handler; } },
  };
  const manager = source.indexOf("  function ensureConnManager()");
  const ipc = source.indexOf('    ipcMain.handle("emrg:respondApproval"');
  assert.notEqual(manager, -1);
  assert.notEqual(ipc, -1);
  vm.runInNewContext(`
    ${source.slice(manager, source.indexOf("\n  //", manager))}
    ensureConnManager();
    ${source.slice(ipc, source.indexOf('    ipcMain.handle(', ipc + 1))}
  `, scope);

  function socket() {
    const ws = new EventEmitter();
    const id = ++sockets;
    ws.readyState = 1;
    ws.send = (text, callback) => {
      sent.push({ socket: id, data: JSON.parse(text) });
      callback?.();
    };
    ws.disconnect = () => {
      ws.readyState = 3;
      ws.emit("close");
    };
    return ws;
  }

  return {
    frames, sent, socket, webContents,
    open(sid) {
      let listener;
      const ws = socket();
      const conn = {
        ws, connected: true,
        onEvent(fn) { listener = fn; },
        sendCommand(type, data) { this.ws.send(JSON.stringify({ type, ...data })); },
      };
      active = conn;
      onOpen(sid, conn, "fixture");
      return { conn, ws, emit: (type, data) => listener(type, data) };
    },
    async respond(payload, frame = webContents.mainFrame) {
      const result = await respond({ sender: webContents, senderFrame: frame }, payload);
      return result.ok;
    },
  };
}

function ask(connection, sessionId = "session-a") {
  connection.emit("approval_request", {
    session_id: sessionId, request_id: "appr-1", question: "Approve?", timeout_seconds: 30,
  });
}

test("the actual frame socket receives the exact session's decision after an active chat change", async () => {
  const h = harness();
  // The event envelope names its real session even if the transport is registered under another key.
  const original = h.open("transport");
  ask(original);
  h.open("session-b");
  const deliveryId = h.frames[0].data.delivery_id;
  const answer = { sessionId: "session-a", requestId: "appr-1", approved: true, deliveryId };
  assert.equal(await h.respond({ ...answer, sessionId: "session-b" }), false);
  assert.equal(await h.respond(answer, {}), false);
  assert.equal(await h.respond(answer), true);
  assert.equal(await h.respond(answer), false);
  assert.deepEqual(h.sent, [{
    socket: 1,
    data: { type: "approval_response", session_id: "session-a", request_id: "appr-1", approved: true },
  }]);
});

test("replacing or closing the original socket retires an unanswered decision", async () => {
  const h = harness();
  const original = h.open("session-a");
  ask(original);
  const deliveryId = h.frames[0].data.delivery_id;
  const answer = { sessionId: "session-a", requestId: "appr-1", approved: true, deliveryId };
  original.conn.ws = h.socket();
  original.ws.disconnect();
  assert.equal(h.frames.at(-1).data.outcome, "connection_lost");
  assert.equal(h.frames.at(-1).data.delivery_id, deliveryId);
  const replacement = h.open("session-a");
  assert.equal(await h.respond(answer), false);
  assert.deepEqual(h.sent, []);
  ask(replacement);
  const newDelivery = h.frames.at(-1).data.delivery_id;
  assert.notEqual(newDelivery, deliveryId);
  assert.equal(await h.respond(answer), false);
  assert.equal(await h.respond({ ...answer, deliveryId: newDelivery, approved: false }), true);
  assert.equal(h.sent[0].socket, 3);
  assert.equal(h.sent[0].data.approved, false);
});

test("a resolution from another session neither closes the prompt nor consumes its route", async () => {
  const h = harness();
  const original = h.open("session-a");
  ask(original);
  const other = h.open("session-b");
  const answer = { sessionId: "session-a", requestId: "appr-1", approved: true,
    deliveryId: h.frames[0].data.delivery_id };
  other.emit("approval_resolved", { session_id: "session-b", request_id: "appr-1", outcome: "cancelled" });
  assert.equal(h.frames.length, 1);
  original.emit("approval_resolved", { session_id: "session-a", request_id: "appr-1", outcome: "cancelled" });
  assert.equal(h.frames.at(-1).data.delivery_id, answer.deliveryId);
  assert.equal(await h.respond(answer), false);
  assert.deepEqual(h.sent, []);
});
