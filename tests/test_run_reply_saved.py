"""A run's reply and its files reach its chat's history with no window connected — offline, SQLite.

Chat messages were saved only by the page, so a run that ended while no window handled it (the
network dropped, the tab was closed, another tab held the chat's run) left its chat with the question
and the plan but no answer: conversations 97 and 106 on staging (runs d345a3715e1e and fc979ee2fc6c),
whose files were on disk. The gateway now saves the turn's reply and its files itself, before it sends
the event that ends the turn (``gateway/run_history.py``), and the page's own save of the same message,
keyed by the turn's stream id, returns that copy instead of adding one.
"""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

APP_JS = Path(__file__).resolve().parents[1] / "frontend" / "console" / "app.js"

FILES = [{"name": "summary.md", "url": "/api/file/root/r1/report/summary.md"}]


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    """A fresh SQLite account database, a client signed in as its admin, and the gateway module."""
    url = f"sqlite:///{(tmp_path / 'chat.db').as_posix()}"
    monkeypatch.setenv("AISCIENTIST_DATABASE_URL", url)
    monkeypatch.setenv("AISCIENTIST_SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("AISCIENTIST_ADMIN_USER", "root")
    monkeypatch.setenv("AISCIENTIST_ADMIN_PASSWORD", "rootpass1")
    from aiscientist.gateway import auth, auth_routes, db, models  # noqa: F401
    importlib.reload(db)
    importlib.reload(models)
    from aiscientist.gateway import metadata_store
    importlib.reload(metadata_store)
    importlib.reload(auth)
    importlib.reload(auth_routes)
    db.reset(url)
    db.init_db()
    auth_routes.ensure_bootstrap_admin()

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aiscientist.gateway import app as gw_app
    monkeypatch.setattr(gw_app, "_AUTH_ENABLED", True)
    monkeypatch.setattr(gw_app, "auth_routes", auth_routes, raising=False)
    api = FastAPI()
    api.include_router(auth_routes.router)
    client = TestClient(api)
    assert client.post("/api/auth/login", json={"username": "root", "password": "rootpass1"}).status_code == 200
    with db.session_scope() as s:
        uid = s.query(models.User).filter_by(username="root").one().id
    yield {"client": client, "gw": gw_app, "uid": uid, "auth_routes": auth_routes, "db": db, "models": models}
    gw_app.CONNECTIONS.clear()


def _conn(c, user_id="own"):
    from aiscientist.gateway.settings import HPCSettings
    conn = c["gw"].Connection(HPCSettings(), mock=True, loop=asyncio.new_event_loop(), username="root")
    conn.app_user_id = c["uid"] if user_id == "own" else user_id
    return conn


def _chat(c, question="Cluster the retina"):
    client = c["client"]
    cid = client.post("/api/conversations", json={"title": "t"}).json()["conversation"]["id"]
    client.post(f"/api/conversations/{cid}/messages", json={"role": "user", "content": question})
    return cid


def _messages(c, cid):
    return c["client"].get(f"/api/conversations/{cid}").json()["messages"]


def _turn(conn, conversation_id, events, run_id="r1"):
    """Run one turn as a run's own task does: its scope, chat_start, ``events``, then its end. No
    window is subscribed. Returns the run."""
    def go():
        run = conn.begin_run(str(conversation_id))
        conn.bind_run_id(run, run_id)
        run.running = True
        conn.push({"type": "chat_start"})
        for ev in events:
            conn.push(dict(ev))
        run.running = False
        conn.end_run(run)
        return run
    return contextvars.copy_context().run(go)


RUN_EVENTS = [
    {"type": "chat_thinking", "token": "Planning the QC."},
    {"type": "lab_progress", "text": "Step 1: QC", "level": "info"},
    {"type": "step_code", "code": "a = 1"},
    {"type": "step_code", "code": "a = 2"},          # the page keeps the last of code blocks in a row
    {"type": "run_job", "job_id": "4242", "state": "RUNNING", "name": "cellqc", "step": "Step 1: QC"},
    {"type": "step_state", "step": 1, "text": "QC", "state": "done"},
    {"type": "step_state", "step": 2, "text": "Clusters", "state": "processing"},
    {"type": "chat_token", "token": "Found 10 clusters."},
    {"type": "chat_done"},
    {"type": "artifacts", "items": FILES, "bundle_url": "/api/bundle/root/r1"},
    {"type": "run_complete", "run_id": "r1"},
]


def test_a_run_s_reply_and_files_reach_its_chat_with_no_window(ctx):
    cid = _chat(ctx)
    run = _turn(_conn(ctx), cid, RUN_EVENTS)
    msgs = _messages(ctx, cid)
    assert [(m["role"], m["kind"]) for m in msgs] == [("user", "text"), ("assistant", "text"),
                                                      ("assistant", "artifacts")]
    reply, files = msgs[1], msgs[2]
    assert reply["content"] == "Found 10 clusters."
    meta = reply["meta"]
    assert meta["stream_id"] == run.stream_id and meta["outcome"] == "done"
    assert meta["thinking"] == "Planning the QC."
    assert meta["feed"] == [{"kind": "line", "text": "Step 1: QC", "level": "info"}, {"kind": "code", "code": "a = 2"}]
    assert [(j["job_id"], j["state"], j["name"]) for j in meta["jobs"]] == [("4242", "RUNNING", "cellqc")]
    # where each step ended: the one still processing when the run ended did not finish
    assert [(s["step"], s["state"]) for s in meta["steps"]] == [(1, "done"), (2, "stopped")]
    assert meta["steps_run"] == "r1" and isinstance(meta["ms"], int) and meta["ms"] >= 0
    assert files["content"] == "" and files["meta"] == {"items": FILES, "bundleUrl": "/api/bundle/root/r1",
                                                         "stream_id": run.stream_id}


def test_the_page_saving_the_same_reply_adds_no_copy(ctx):
    """The page saves the reply and the files too, as it always did (``syncMessage``): the gateway's
    copy is already there, so each save returns it."""
    client = ctx["client"]
    cid = _chat(ctx)
    run = _turn(_conn(ctx), cid, RUN_EVENTS)
    before = _messages(ctx, cid)
    answer = {"role": "assistant", "content": "Found 10 clusters.", "kind": "text",
              "meta": {"thinking": "", "feed": [], "jobs": [], "outcome": "done", "ms": 5, "stream_id": run.stream_id}}
    files = {"role": "assistant", "content": "", "kind": "artifacts",
             "meta": {"items": FILES, "bundleUrl": "/api/bundle/root/r1", "stream_id": run.stream_id}}
    for payload in (answer, files, answer):          # two windows, or a reconnect's replay
        saved = client.post(f"/api/conversations/{cid}/messages", json=payload).json()
        assert saved["duplicate"] is True
    assert _messages(ctx, cid) == before


def test_a_reply_the_page_saved_first_is_not_saved_again(ctx):
    """A window that saved the turn before the gateway did (its own save of the same stream id):
    the gateway's save finds it and adds nothing."""
    client = ctx["client"]
    cid = _chat(ctx)
    conn = _conn(ctx)

    def page_saves_first():
        run = conn.begin_run(str(cid))
        conn.bind_run_id(run, "r2")
        conn.push({"type": "chat_start"})
        conn.push({"type": "chat_token", "token": "Done."})
        client.post(f"/api/conversations/{cid}/messages",
                    json={"role": "assistant", "content": "Done.", "kind": "text", "meta": {"stream_id": run.stream_id}})
        conn.push({"type": "chat_done"})
        conn.end_run(run)
    contextvars.copy_context().run(page_saves_first)
    assert [m["content"] for m in _messages(ctx, cid)] == ["Cluster the retina", "Done."]


def test_a_stopped_or_failed_turn_and_a_plan_waiting_for_review(ctx):
    conn = _conn(ctx)
    stopped, failed, planned = _chat(ctx), _chat(ctx), _chat(ctx)
    _turn(conn, stopped, [{"type": "lab_progress", "text": "Step 1", "level": "info"}, {"type": "chat_stopped"}], "r3")
    _turn(conn, failed, [{"type": "lab_progress", "text": "Step 1", "level": "info"}, {"type": "chat_token", "token": "partial"},
                         {"type": "chat_error", "message": "boom"}], "r4")
    _turn(conn, planned, [{"type": "lab_progress", "text": "Planning", "level": "info"},
                          {"type": "chat_stopped", "awaiting_plan": True}], "r5")
    s, f, p = (_messages(ctx, cid)[-1] for cid in (stopped, failed, planned))
    assert (s["content"], s["meta"]["outcome"]) == ("_⏹ Stopped._", "stopped")
    assert (f["content"], f["meta"]["outcome"]) == ("**Chat error:** boom", "error")
    # the planning turn, as the page saves it: no answer yet, and no time counted for the review
    assert (p["content"], p["meta"]["outcome"], p["meta"]["ms"]) == ("", "done", None)
    assert p["meta"]["feed"] == [{"kind": "line", "text": "Planning", "level": "info"}]


def test_a_quick_answer_is_saved_as_the_page_saves_it(ctx):
    cid = _chat(ctx, "What is RPE65?")
    run = _turn(_conn(ctx), cid, [{"type": "chat_token", "token": "A retinal isomerase."}, {"type": "chat_done"}])
    reply = _messages(ctx, cid)[-1]
    assert reply["content"] == "A retinal isomerase." and reply["meta"] == {"stream_id": run.stream_id}


def test_one_turn_is_saved_once(ctx):
    """A second terminal event of a turn that has ended (a late Stop, an error after the reply) is not
    a second reply; nor is a turn that showed nothing a reply."""
    cid, empty = _chat(ctx), _chat(ctx)
    conn = _conn(ctx)
    _turn(conn, cid, [{"type": "chat_token", "token": "Done."}, {"type": "chat_done"},
                      {"type": "chat_stopped"}, {"type": "chat_error", "message": "late"}])
    _turn(conn, empty, [{"type": "chat_done"}], "r6")
    assert [m["content"] for m in _messages(ctx, cid)] == ["Cluster the retina", "Done."]
    assert len(_messages(ctx, empty)) == 1


def test_nothing_is_saved_without_an_account_or_into_another_account_s_chat(ctx):
    db, models = ctx["db"], ctx["models"]
    ctx["client"].post("/api/admin/users", json={"username": "pat", "password": "patpass12"})
    with db.session_scope() as s:
        conv = models.Conversation(user_id=s.query(models.User).filter_by(username="pat").one().id, title="theirs")
        s.add(conv)
        s.commit()
        theirs = conv.id
    events = [{"type": "chat_token", "token": "secret"}, {"type": "chat_done"},
              {"type": "artifacts", "items": FILES, "bundle_url": "/api/bundle/root/r1"}]
    _turn(_conn(ctx), theirs, events)                    # root's run naming pat's chat
    _turn(_conn(ctx), "local-3f2a", events, "r7")        # a chat kept only in the browser
    _turn(_conn(ctx, user_id=None), _chat(ctx), events, "r8")   # a session with no account
    with db.session_scope() as s:
        assert s.query(models.Message).filter_by(conversation_id=theirs).count() == 0
        assert s.query(models.Message).filter(models.Message.role == "assistant").count() == 0


def test_saves_of_one_message_at_the_same_moment_keep_one_copy(ctx):
    cid = _chat(ctx)
    save = ctx["auth_routes"].save_run_message
    message = {"role": "assistant", "content": "Done.", "kind": "text", "meta": {"stream_id": "s-race"}}
    start, results = threading.Barrier(6), []

    def worker():
        start.wait()
        results.append(save(ctx["uid"], cid, message))
    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1
    assert [m["content"] for m in _messages(ctx, cid)] == ["Cluster the retina", "Done."]


# The page's payload for the same turn (``serverMsgPayload`` on the message ``finishAssistantTurn`` and
# ``appendArtifacts`` build) is the gateway's, so whichever is saved first, the chat reads the same.
HARNESS = r"""
const vm = require("vm");
const src = require("fs").readFileSync(0, "utf8");
const api = vm.runInNewContext(src + "\n;({ serverMsgPayload })", { JSON, Array, Object });
const turn = JSON.parse(process.argv[1]);
console.log(JSON.stringify([api.serverMsgPayload(turn.answer), api.serverMsgPayload(turn.files)]));
"""


def test_the_page_and_the_gateway_save_the_same_message():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    from aiscientist.gateway import run_history, run_steps

    stream = {"text": "Found 10 clusters.", "thinking": "Planning.", "stream_id": "s9", "run_id": "r9",
              "progress": [{"kind": "line", "text": "Step 1: QC", "level": "info"}, {"kind": "code", "code": "x"}],
              "jobs": {"7": {"job_id": "7", "state": "COMPLETED"}}, "steps": {}, "started_at": 0.0}
    run_steps.merge_step_state(stream["steps"], {"step": 1, "text": "QC", "state": "done", "at": 1.0})
    answer = run_history.answer_message(stream, {"type": "chat_done"}, now=2.0)
    files = run_history.artifacts_message(stream, {"type": "artifacts", "items": FILES, "bundle_url": "/b"})
    meta = answer["meta"]
    page_turn = {   # what finishAssistantTurn / appendArtifacts push for the same turn
        "answer": {"role": "assistant", "content": answer["content"], "thinking": meta["thinking"],
                   "feed": meta["feed"], "jobs": meta["jobs"], "steps": meta["steps"], "stepsRun": "r9",
                   "outcome": "done", "ms": meta["ms"], "streamId": "s9"},
        "files": {"role": "assistant", "kind": "artifacts", "items": FILES, "bundleUrl": "/b", "streamId": "s9"}}
    source = APP_JS.read_text(encoding="utf-8")
    block = source[source.index("function serverMsgPayload("):source.index("function syncMessage(")]
    done = subprocess.run([node, "-e", HARNESS, json.dumps(page_turn)], input=block,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    page_answer, page_files = json.loads(done.stdout)
    assert page_answer == answer and page_files == files
    assert meta["ms"] == 2000


# --- each step's record and the run's cost --------------------------------------------------------

PROVENANCE = {"type": "step_provenance", "id": 1, "step": "Run QC on the retina sample", "status": "used",
              "planned_tools": [{"tool": "run_cellqc", "provider": "mcp", "server": "cellqc", "version": "0.0.7"}],
              "planned_skills": [{"name": "cellqc", "version": "0.2.20"}],
              "tools": [{"tool": "run_cellqc", "provider": "mcp", "server": "cellqc", "version": "0.0.7", "ok": True},
                        {"tool": "run_code", "provider": "local", "server": "local", "version": "", "ok": False}],
              "skills": [{"name": "cellqc", "version": "0.2.21", "status": "used"}],
              "provider_changes": [{"tool": "run_cellqc", "from": "local", "to": "mcp"}]}
USAGE = {"type": "run_usage",
         "estimate": {"rates_configured": True, "currency": "USD",
                      "total": {"seconds": [1800, 5400], "cpu_hours": [0.125, 2.5], "gpu_hours": [0, 0],
                                "cost": [0.125, 1234.56], "rough": True}},
         "actual": {"seconds": 2730, "cpu_hours": 1.25, "gpu_hours": 0, "cost": 0.135, "rough": True, "calls": 3}}


def test_each_step_s_record_and_the_run_s_cost_reach_its_chat_with_no_window(ctx):
    """The page saves a step's record of its tools and skills, and the run's resources and cost, as
    chat messages of their own; with no window they were lost. The gateway saves them, once."""
    client = ctx["client"]
    cid = _chat(ctx)
    events = [PROVENANCE, {"type": "chat_token", "token": "QC done."}, {"type": "chat_done"},
              {"type": "artifacts", "items": FILES, "bundle_url": "/api/bundle/root/r6"}, USAGE]
    _turn(_conn(ctx), cid, events, run_id="r6")
    msgs = _messages(ctx, cid)
    assert [m["content"].split("\n")[0] for m in msgs] == [
        "Cluster the retina", "**Step 1: Run QC on the retina sample**", "QC done.", "", "**Run resources and cost**"]
    record, usage = msgs[1], msgs[4]
    assert record["meta"] == {"stream_id": "provenance:r6:1:used:2"}
    assert usage["meta"] == {"stream_id": "usage:r6"}
    # The page's own saves of the same two messages return these copies.
    for m in (record, usage):
        saved = client.post(f"/api/conversations/{cid}/messages",
                            json={"role": "assistant", "content": m["content"], "kind": "text", "meta": m["meta"]}).json()
        assert saved["duplicate"] is True
    assert len(_messages(ctx, cid)) == 5


def test_a_run_with_no_actual_figures_saves_no_cost():
    from aiscientist.gateway import run_history
    assert run_history.usage_message({"stream_id": "s"}, {"type": "run_usage", "estimate": {}}) is None


RECORDS_HARNESS = r"""
const vm = require("vm");
const src = require("fs").readFileSync(0, "utf8");
const api = vm.runInNewContext(src + "\n;({ stepProvenanceMarkdown, runUsageMarkdown })",
                               { JSON, Array, Object, Number, String, Math });
const cases = JSON.parse(process.argv[1]);
console.log(JSON.stringify({ provenance: cases.provenance.map(api.stepProvenanceMarkdown),
                             usage: cases.usage.map(api.runUsageMarkdown) }));
"""


def test_the_page_and_the_gateway_write_the_same_step_record_and_cost():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    from aiscientist.gateway import run_history
    source = APP_JS.read_text(encoding="utf-8")
    names = ("planSettingText", "planToolText", "planSkillText", "stepProvenanceMarkdown", "estimateNumber",
             "estimateRange", "estimateCell", "runUsageMarkdown")
    block = "".join(_js_function(source, n) for n in names)
    provenance = [PROVENANCE,
                  {"id": 2, "step": "Cluster", "status": "failed", "tools": [{"tool": "run_leiden", "ok": False}]},
                  {"step": "Skipped step", "status": "skipped", "planned_skills": [{"name": "x"}], "skills": []},
                  {"id": 4, "step": "Settings", "status": "used", "provider_changes": [{"resolution": [0.5, 1.0]},
                                                                                       {"note": ""}, None, True]}]
    usage = [USAGE,
             {"estimate": {"total": {"unknown": True}}, "actual": {"seconds": 59, "cpu_hours": 0.004, "gpu_hours": 0,
                                                                   "cost": 0, "rough": False}},
             {"estimate": {"rates_configured": True, "currency": "E|R", "total": {"partial": True,
                           "seconds": [7200, 7200], "cpu_hours": [3, 3.04], "gpu_hours": [1, 1.5], "cost": [2, 9]}},
              "actual": {"cpu_hours": 12345.678, "cost": 9.995}}]
    done = subprocess.run([node, "-e", RECORDS_HARNESS, json.dumps({"provenance": provenance, "usage": usage})],
                          input=block, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    page = json.loads(done.stdout)
    assert page["provenance"] == [run_history.provenance_markdown(r) for r in provenance]
    assert page["usage"] == [run_history.usage_markdown(u) for u in usage]


def _js_function(source: str, name: str) -> str:
    """The whole text of ``function name(…) { … }``, by matching braces."""
    start = source.index(f"function {name}(")
    depth, i = 0, source.index("{", source.index(")", start))
    while True:
        ch = source[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
        if depth == 0:
            return source[start:i] + "\n"
