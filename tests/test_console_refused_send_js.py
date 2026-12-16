"""A question the server refuses is not left in the chat, under node.

The console showed and saved a question before ``/api/lab`` answered. When the server refused it (409:
a run already going in this chat, the budget, too many runs), the text came back to the composer but
the saved question stayed in the chat, so sending it again put it there twice. Now the question is
shown at once but saved to the chat only once the server has taken it, and a refused one is taken
back out. This runs those parts of ``frontend/console/app.js`` with the page's globals stubbed, like
``test_console_composer_js.py``. Skipped where node is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "frontend" / "console" / "app.js"


def _function(source: str, name: str) -> str:
    """The whole text of ``function name(…) { … }`` (or ``async function``), by matching braces."""
    start = source.index(f"function {name}(")
    if source[start - 6:start] == "async ":
        start -= 6
    depth, i = 0, source.index("{", source.index(")", start))
    while True:
        ch = source[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
        if depth == 0:
            return source[start:i] + "\n"


HARNESS = r"""
const vm = require("vm");
const src = require("fs").readFileSync(0, "utf8");
const calls = [];
const stream = { children: [], querySelector: () => null, scrollTop: 0, scrollHeight: 0,
                 appendChild(el) { el.isConnected = true; el.remove = () => { el.isConnected = false; }; this.children.push(el); } };
const title = { textContent: "" };
const sandbox = {
  state: { activeId: "A", sessions: [{ id: "A", cid: 7, title: "New chat", messages: [] }] },
  $: (id) => (id === "chatStream" ? stream : title),
  activeSession() { return sandbox.state.sessions[0]; },
  sessionTitle: (t) => t.slice(0, 20),
  renderSessionList() {}, persistSessions() { calls.push("persist"); },
  messageEl: (m) => ({ msg: m }),
  authed: () => true,
  api: (method, url, body) => { calls.push([method, url, body]); return Promise.resolve({}); },
  syncMessage(s, m) { calls.push(["sync", s.id, m.content]); },
};
const fns = vm.runInNewContext(src + ";({ appendUserMessage, keepUserMessage, dropUserMessage })", sandbox);
const S = sandbox.state.sessions[0];
const out = {};
// Refused: shown at once, never saved, taken back out, the chat's title as it was.
let sent = fns.appendUserMessage("List every HI gene", [], { save: false });
out.shown = { messages: S.messages.length, el: sent.el.isConnected, title: S.title, saved: calls.filter((c) => c !== "persist").length };
fns.dropUserMessage(sent);
out.refused = { messages: S.messages.length, el: sent.el.isConnected, title: S.title, shownTitle: title.textContent,
                saved: calls.filter((c) => c !== "persist").length };
// Taken: saved once, with the title it gave the chat.
calls.length = 0;
sent = fns.appendUserMessage("List every HI gene", [], { save: false });
fns.keepUserMessage(sent);
out.taken = { messages: S.messages.map((m) => m.content), title: S.title, saved: calls.filter((c) => c !== "persist") };
// A steering message during a run is saved at once, as before.
calls.length = 0;
fns.appendUserMessage("also check RHO");
out.steer = calls.filter((c) => c !== "persist");
console.log(JSON.stringify(out));
"""


def _run(code: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "-e", HARNESS], input=code, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_refused_question_is_taken_back_out_of_the_chat_and_a_taken_one_is_saved_once():
    source = APP_JS.read_text(encoding="utf-8")
    code = "".join(_function(source, n) for n in
                   ("pushMessage", "saveTitle", "appendUserMessage", "keepUserMessage", "dropUserMessage"))
    out = _run(code)
    assert out["shown"] == {"messages": 1, "el": True, "title": "List every HI gene", "saved": 0}
    assert out["refused"] == {"messages": 0, "el": False, "title": "New chat", "shownTitle": "New chat", "saved": 0}
    assert out["taken"]["messages"] == ["List every HI gene"] and out["taken"]["title"] == "List every HI gene"
    assert out["taken"]["saved"] == [
        ["PATCH", "/api/conversations/7", {"title": "List every HI gene", "title_source": "prompt"}],
        ["sync", "A", "List every HI gene"]]
    assert out["steer"] == [["sync", "A", "also check RHO"]]


def test_the_send_saves_the_question_only_after_the_server_takes_it():
    send = _function(APP_JS.read_text(encoding="utf-8"), "sendChat")
    assert "appendUserMessage(text, images, { save: false })" in send
    give_back = send[send.index("const giveBack = () => {"):]
    assert give_back.index("dropUserMessage(sent)") < give_back.index("};")
    # Every refusal goes through giveBack; the question is kept only after the last refusal check.
    assert send.count("giveBack();") >= 4
    assert send.index("keepUserMessage(sent)") > send.rindex("if (!res.ok)")
