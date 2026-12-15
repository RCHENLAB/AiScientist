"""A RetiGene curation's model cost on the plan card, before anything is spent (RCHENLAB/AiScientist#179).

A curation was planned and approved without the server's own estimate: the plan card said nothing of what it
would cost on the user's key. ``gateway/curation_estimate`` gets the server's estimate (``estimate_only=true``,
an HPC3 job, kept for later plans) while the plan is drafted, puts it on the card with the cap the plan is
approved with, and writes that cap into the curation step's settings, which the run applies. These tests pin
the pieces: the estimate's arguments and summary, the cap, the cache and the estimator, what the card says on a
priced key, on the shared model and when the session cannot run it, the cap in the approved plan, and the
card itself (under node).
"""
from __future__ import annotations

import contextvars
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiscientist.agents import retigene
from aiscientist.agents.plan_doc import PlanDoc, PlanStep, dump_plan_yaml, parse_plan_yaml, pin_args, with_settings
from aiscientist.gateway import curation_estimate as ce
from aiscientist.gateway import mcp_model_relay, saved_plans
from aiscientist.gateway.curation_cap import UserCaps

ESTIMATE = {"genes": 312, "sentences": 2400, "calls": [1190, 1350], "input_tokens": [900000, 1200000],
            "output_tokens": [380000, 560000], "cost_usd": [0.214, 0.381], "minutes": [4.1, 6.2]}


def server_out(**result):
    """What the bridge returns for ``submit_curation(estimate_only=true)``."""
    return {"status": "ok", "returncode": 0, "result": {
        "curation_id": "haploinsufficiency-0123456789ab", "estimate": ESTIMATE, "state": "ESTIMATE", **result},
        "mcp": {"name": "retigene-rag", "version": "0.0.10"}}


def plan_yaml(*steps: PlanStep) -> str:
    return dump_plan_yaml(PlanDoc("Which genes do the RetiGene papers report as haploinsufficient?", steps or (
        PlanStep(id="s1", text="**Search** — Find dosage sentences with `search_sentences`.",
                 tool="search_sentences", runs_on="hpc:literature"),
        PlanStep(id="s2", text="**Curate** — Run `submit_curation` over the RetiGene corpus.",
                 tool="submit_curation", runs_on="hpc:literature"),
        PlanStep(id="s3", text="**Read** — Read the A genes in their papers with `verify_genes`.",
                 tool="verify_genes", runs_on="hpc:literature"))))


def priced(cap=4.0):
    return mcp_model_relay.Binding(complete=None, model="claude-haiku-5-5", metered=True, rates=(1.0, 5.0), cap=cap)


def free():
    return mcp_model_relay.Binding(complete=None, model="deepseek-v4.1-flash", metered=False)


def key_of(args, b):
    return ce.cache_key(args, version="0.0.10", index="/dfs3b/retigene", model=b.model, rates=b.rates)


class Calls:
    """The curation tool as the estimator calls it: records each call's arguments."""

    def __init__(self, out=None, *, gate: "threading.Event | None" = None):
        self.args, self.out, self.gate = [], out if out is not None else server_out(), gate

    def __call__(self, args):
        self.args.append(args)
        if self.gate is not None:
            self.gate.wait(10)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


def costs(yaml_text, binding, calls=None, **kw):
    estimator = ce.Estimator(calls or Calls(), ce.EstimateCache()) if calls is not False else None
    kw.setdefault("wait_s", 10)
    return ce.plan_costs(yaml_text, tool="submit_curation", question="Which genes are haploinsufficient?",
                         binding=binding if callable(binding) else (lambda: binding), estimator=estimator,
                         key_of=key_of, **kw)


# --- the estimate's arguments, its summary and the cap ----------------------------------------------------


def test_the_estimate_asks_the_server_for_the_planned_terms_without_a_model_call():
    assert retigene.estimate_arguments({}, "  Which   genes? ") == {"question": "Which genes?", "estimate_only": True}
    planned = retigene.estimate_arguments({"question": "HI genes", "terms": ["one copy", " ", "dosage"],
                                           "max_cost_usd": 2}, "ignored")
    assert planned == {"question": "HI genes", "terms": ["one copy", "dosage"], "estimate_only": True}
    assert retigene.estimate_arguments(None, "")["question"]           # the server needs a question
    # the cache key reads the terms in any order or case, never the question
    a = key_of({"question": "x", "terms": ["Dosage", "one copy"]}, priced())
    assert a == key_of({"question": "y", "terms": ["one copy", "dosage"]}, priced())
    assert a != key_of({"question": "x", "terms": ["dosage"]}, priced())
    assert a != key_of({"question": "x", "terms": ["Dosage", "one copy"]},
                       mcp_model_relay.Binding(complete=None, model="claude-sonnet-5-5", metered=True, rates=(3, 15)))


def test_the_summary_says_what_the_card_needs_and_nothing_it_cannot_stand_behind():
    s = retigene.estimate_summary(server_out())
    assert s == {"state": "ESTIMATE", "curation_id": "haploinsufficiency-0123456789ab", "genes": 312,
                 "sentences": 2400, "calls": [1190.0, 1350.0], "input_tokens": [900000.0, 1200000.0],
                 "output_tokens": [380000.0, 560000.0], "cost_usd": [0.214, 0.381], "minutes": [4.1, 6.2]}
    assert retigene.estimate_summary(server_out(reused=True, state="COMPLETED"))["state"] == "REUSED"
    assert retigene.estimate_summary({"status": "error", "error": "MCP retigene-rag: no\n index"}) == \
        {"state": "ERROR", "error": "MCP retigene-rag: no index"}
    assert retigene.estimate_summary(server_out(error="ValueError: no HGNC gene"))["state"] == "ERROR"
    assert retigene.estimate_summary(server_out(estimate={}))["error"] == "the server returned no cost estimate"


@pytest.mark.parametrize("high, budget, cap", [(0.381, 4.0, 0.6), (0.05, 4.0, 0.5), (2.0, 20.0, 3.0),
                                                (0.381, 0.3, 0.3), (0.4, None, 0.6), (0.4, 0.55, 0.55)])
def test_the_cap_is_the_estimates_upper_end_with_headroom_never_past_the_budget(high, budget, cap):
    assert retigene.approved_cap(high, budget) == cap


# --- the cache and the estimator ---------------------------------------------------------------------------


def test_the_cache_keeps_estimates_a_week_on_disk_and_nothing_else(tmp_path):
    now = [1000.0]
    cache = ce.EstimateCache(tmp_path / "state" / ce.CACHE_FILE, clock=lambda: now[0])
    summary = retigene.estimate_summary(server_out())
    cache.put("k", {**summary, "cached": True})
    cache.put("reused", {"state": "REUSED"})
    cache.put("failed", {"state": "ERROR", "error": "x"})
    again = ce.EstimateCache(tmp_path / "state" / ce.CACHE_FILE, clock=lambda: now[0])   # a restart
    assert again.get("k") == summary and again.get("reused") is None and again.get("failed") is None
    now[0] += ce.CACHE_TTL_S + 1
    assert again.get("k") is None


def test_the_estimator_runs_each_estimate_once_and_tries_a_failed_one_again():
    calls = Calls()
    est = ce.Estimator(calls, ce.EstimateCache())
    args = retigene.estimate_arguments({}, "q")
    assert est.start(args, "k") is True and est.start(args, "k") is False
    assert est.result(args, "k", wait_s=5)["cost_usd"] == [0.214, 0.381]
    assert len(calls.args) == 1 and calls.args[0]["estimate_only"] is True
    # another run of the same curation reads it from the cache: no job
    other = ce.Estimator(Calls(), est._cache)
    assert other.start(args, "k") is False and other.result(args, "k", wait_s=0)["cached"] is True
    broken = Calls(RuntimeError("ssh dropped"))
    est = ce.Estimator(broken, ce.EstimateCache())
    assert est.result(args, "k", wait_s=5) == {"state": "ERROR", "error": "RuntimeError: ssh dropped"}
    broken.out = server_out()
    assert est.result(args, "k", wait_s=5)["state"] == "ESTIMATE" and len(broken.args) == 2


def test_the_card_does_not_wait_past_its_limit_or_a_stop():
    gate = threading.Event()
    calls = Calls(gate=gate)
    est = ce.Estimator(calls, ce.EstimateCache())
    args = retigene.estimate_arguments({}, "q")
    started = time.monotonic()
    assert est.result(args, "k", wait_s=0.2, poll_s=0.05)["state"] == "PENDING"
    assert est.result(args, "k", wait_s=5, should_stop=lambda: True)["state"] == "STOPPED"
    assert time.monotonic() - started < 3
    gate.set()                                                   # it comes back later: the next plan has it
    assert est.result(args, "k", wait_s=5)["state"] == "ESTIMATE" and len(calls.args) == 1


# --- an estimate still in the HPC3 queue does not hold the card ---------------------------------------------


def test_the_card_waits_at_most_90_seconds_by_default(monkeypatch):
    monkeypatch.delenv("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", raising=False)
    assert ce.DEFAULT_WAIT_S == 90 and ce.wait_seconds() == 90


def _wait_for(items, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not items and time.monotonic() < deadline:
        time.sleep(0.02)
    return items


def test_an_estimate_not_back_in_time_leaves_the_budgets_cap_and_is_added_to_the_card_later(tmp_path):
    gate = threading.Event()
    calls = Calls(gate=gate)                                     # still in the HPC3 queue
    est = ce.Estimator(calls, ce.EstimateCache())
    text = plan_yaml()
    entries, doc = ce.plan_costs(text, tool="submit_curation", question="Which genes are haploinsufficient?",
                                 binding=lambda: priced(cap=4.0), estimator=est, key_of=key_of, wait_s=0.1,
                                 ceiling_usd=20.0)
    [e] = entries
    assert e["state"] == "PENDING" and "no answer from HPC3 after" in e["error"]
    # the cap without an estimate: what is left of the budget (at most the $20 a curation may spend)
    assert (e["cap_usd"], e["cap_source"], e["ceiling_usd"]) == (4.0, "budget", 20.0) and "starts" not in e
    assert e["estimate_key"] == key_of(retigene.estimate_arguments({}, "Which genes are haploinsufficient?"),
                                       priced())
    assert doc == text                                           # nothing pinned: the run applies that cap
    saved_plans.save(tmp_path, doc, source="draft", prompt={"model_costs": entries})
    pushed: list = []

    def fill(key, summary):                                      # what the gateway does (fill_late_estimate)
        waiting = saved_plans.update_waiting(tmp_path, lambda p, y: ce.fill_card(p, y, key, summary))
        if waiting is not None:
            pushed.append(waiting["prompt"]["model_costs"])

    assert ce.follow_late(entries, est, fill) == 1 and pushed == []
    gate.set()                                                   # it comes back after the card was shown
    [late] = _wait_for(pushed)[0]
    assert late["state"] == "ESTIMATE" and late["late"] is True and late["cost_usd"] == [0.214, 0.381]
    assert (late["cap_usd"], late["cap_source"], late["starts"]) == (0.6, "estimate", True)   # the same rule
    assert "estimate_key" not in late and "error" not in late
    assert saved_plans.build_prompt(tmp_path)["model_costs"] == [late]   # a reload shows it too
    current = saved_plans.load(tmp_path)                         # the same version, with that cap in its step
    assert current["version"] == 1 and current["state"] == "shown"
    assert parse_plan_yaml(current["yaml"]).steps[1].settings == {"max_cost_usd": 0.6}
    assert current["payload"] == parse_plan_yaml(text).agenda()
    assert len(calls.args) == 1


def test_a_late_estimate_leaves_an_answered_card_alone_and_says_what_came_back(tmp_path):
    waiting = {"step": 2, "id": "s2", "state": "PENDING", "error": "x", "cap_usd": 4.0, "cap_source": "budget",
               "estimate_key": "k"}
    summary = retigene.estimate_summary(server_out())
    text = plan_yaml()
    assert ce.fill_card({"model_costs": [waiting]}, text, "other", summary) is None
    assert ce.fill_card({"model_costs": [{**waiting, "state": "ESTIMATE"}]}, text, "k", summary) is None
    assert ce.fill_card({"model_costs": [waiting]}, text, "k", {"state": "STOPPED"}) is None
    saved_plans.save(tmp_path, plan_yaml(), source="draft", state="approved", prompt={"model_costs": [waiting]})
    assert saved_plans.update_waiting(tmp_path, lambda p, y: ce.fill_card(p, y, "k", summary)) is None
    over = ce.late_entry(waiting, {**summary, "cost_usd": [3.0, 6.0]})
    assert (over["cap_usd"], over["starts"]) == (4.0, False)      # never more than the card showed
    failed = ce.late_entry(waiting, {"state": "ERROR", "error": "MCP retigene-rag: down"})
    assert failed["state"] == "ERROR" and failed["cap_usd"] == 4.0 and failed["late"] is True
    assert "cap_usd" not in ce.late_entry(waiting, {"state": "REUSED", "curation_id": "c"})


def test_a_plan_edited_while_its_estimate_runs_waits_for_the_same_job_and_users_stay_apart():
    gate = threading.Event()
    board, cache = ce.JobBoard(), ce.EstimateCache()
    first, second, other = Calls(gate=gate), Calls(), Calls(gate=gate)
    a = ce.Estimator(first, cache, board=board, scope="7")
    b = ce.Estimator(second, cache, board=board, scope="7")     # the same user's next plan
    c = ce.Estimator(other, cache, board=board, scope="8")      # another user: a reused curation is theirs
    args = retigene.estimate_arguments({}, "q")
    assert a.start(args, "k") is True and b.start(args, "k") is False and c.start(args, "k") is True
    called = []
    b.on_done("k", lambda summary: called.append(summary["state"]))
    gate.set()
    assert b.result(args, "k", wait_s=5)["state"] == "ESTIMATE"
    assert _wait_for(called) == ["ESTIMATE"]
    assert (len(first.args), len(second.args), len(other.args)) == (1, 0, 1)
    b.on_done("k", lambda summary: called.append("again"))     # one already back: called at once
    b.on_done("k", lambda summary: 1 / 0)                       # a callback that fails breaks nothing
    assert called == ["ESTIMATE", "again"]


def test_the_wait_counts_from_when_the_estimate_started_so_an_edited_plan_adds_none():
    gate = threading.Event()
    board = ce.JobBoard()
    first = ce.Estimator(Calls(gate=gate), ce.EstimateCache(), board=board, scope="7")
    args = retigene.estimate_arguments({}, "q")
    assert first.result(args, "k", wait_s=0.2, poll_s=0.05)["state"] == "PENDING"
    edited = ce.Estimator(Calls(), ce.EstimateCache(), board=board, scope="7")   # the plan, edited
    started = time.monotonic()
    assert edited.result(args, "k", wait_s=0.2, poll_s=0.05)["state"] == "PENDING"
    assert time.monotonic() - started < 0.1
    gate.set()
    deadline = time.monotonic() + 5
    while not edited.ready("k") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert edited.result(args, "k", wait_s=0.2)["state"] == "ESTIMATE"   # once back, a card has it


def test_the_estimate_runs_in_the_context_of_the_run_that_started_it():
    run = contextvars.ContextVar("run", default=None)
    seen = []
    est = ce.Estimator(lambda args: (seen.append(run.get()), server_out())[1], ce.EstimateCache())
    token = run.set("run-1")
    try:
        assert est.start(retigene.estimate_arguments({}, "q"), "k") is True
    finally:
        run.reset(token)
    assert est.result(retigene.estimate_arguments({}, "q"), "k", wait_s=5)["state"] == "ESTIMATE"
    assert seen == ["run-1"]


# --- what the plan card says -------------------------------------------------------------------------------


def test_a_plan_with_a_curation_shows_its_cost_and_the_cap_it_is_approved_with():
    gate, waited = threading.Event(), []
    calls = Calls(gate=gate)                                     # the HPC3 job is still running
    entries, pinned = costs(plan_yaml(), priced(cap=4.0), calls, on_wait=lambda: (waited.append(1), gate.set()))
    assert entries == [{"step": 2, "id": "s2", "model": "claude-haiku-5-5", "metered": True, "budget_usd": 4.0,
                        **retigene.estimate_summary(server_out()), "cap_usd": 0.6, "cap_source": "estimate",
                        "starts": True}]
    assert calls.args == [{"question": "Which genes are haploinsufficient?", "estimate_only": True}]
    assert waited == [1]                                         # the chat said the card waits for HPC3
    doc = parse_plan_yaml(pinned)
    assert doc.steps[1].settings == {"max_cost_usd": 0.6} and doc.steps[0].settings == {}
    assert "runs_on: hpc:literature" in pinned and "request: Which genes" in pinned
    # approving the plan approves the cap: the run applies it whatever the model sends
    assert pin_args({"question": "q", "max_cost_usd": 5}, doc.steps[1].settings)[0]["max_cost_usd"] == 0.6


def test_the_card_and_the_approved_plan_keep_the_estimate_and_the_cap(tmp_path):
    entries, pinned = costs(plan_yaml(), priced())
    saved_plans.save(tmp_path, pinned, source="draft", prompt={"model_costs": entries, "estimate": None})
    card = saved_plans.build_prompt(tmp_path)                    # also what a reload or a restart shows
    assert card["type"] == "plan_prompt" and card["model_costs"][0]["cost_usd"] == [0.214, 0.381]
    assert card["model_costs"][0]["cap_usd"] == 0.6
    assert card["plan"]["steps"][1]["settings"] == {"max_cost_usd": 0.6}
    approved = parse_plan_yaml(saved_plans.load(tmp_path)["yaml"])  # what the gateway approves
    assert approved.steps[1].settings["max_cost_usd"] == 0.6


def test_a_cap_the_user_set_is_kept_and_a_curation_above_its_cap_is_flagged():
    stated = plan_yaml(PlanStep(id="c", text="Run `submit_curation` with max_cost_usd 0.25.",
                                tool="submit_curation", settings={"max_cost_usd": 0.25}))
    entries, out = costs(stated, priced(), user=UserCaps(request="HI genes, for at most $0.25"))
    assert (entries[0]["cap_usd"], entries[0]["cap_source"], entries[0]["starts"]) == (0.25, "user", False)
    assert out == stated                                         # nothing to write: the plan has its cap
    entries, out = costs(plan_yaml(), priced(cap=0.3))           # less budget left than the estimate's top
    assert (entries[0]["cap_usd"], entries[0]["starts"]) == (0.3, False)
    assert parse_plan_yaml(out).steps[1].settings == {"max_cost_usd": 0.3}
    zero = plan_yaml(PlanStep(id="c", text="Run `submit_curation` with max_cost_usd 0.", tool="submit_curation",
                              settings={"max_cost_usd": 0}))      # 0 is the server's "no limit"
    entries, out = costs(zero, priced())
    assert entries[0]["cap_source"] == "estimate" and parse_plan_yaml(out).steps[0].settings == {"max_cost_usd": 0.6}


def test_on_the_shared_model_the_curation_costs_nothing_and_runs_no_estimate():
    calls = Calls()
    entries, out = costs(plan_yaml(), free(), calls)
    assert entries == [{"step": 2, "id": "s2", "state": "FREE", "model": "deepseek-v4.1-flash", "metered": False}]
    assert calls.args == [] and out == plan_yaml()


def test_a_session_that_cannot_run_the_curation_says_so_before_approval():
    from aiscientist.gateway.app import GatewayError

    def no_budget():
        raise GatewayError("Your API budget for this cycle is used up ($12.00 spent).", stage="corpus")
    entries, out = costs(plan_yaml(), no_budget)
    assert entries == [{"step": 2, "id": "s2", "state": "UNAVAILABLE",
                        "error": "Your API budget for this cycle is used up ($12.00 spent)."}]
    assert out == plan_yaml()


def test_without_an_estimate_the_card_says_why_and_the_budget_still_caps_it():
    entries, out = costs(plan_yaml(), priced(cap=4.0), Calls({"status": "error", "error": "MCP retigene-rag: down"}))
    assert entries[0]["state"] == "ERROR" and entries[0]["error"] == "MCP retigene-rag: down"
    assert (entries[0]["cap_usd"], entries[0]["cap_source"]) == (4.0, "budget") and "starts" not in entries[0]
    assert out == plan_yaml()                                    # the run applies the budget's cap itself


def test_an_estimate_alone_or_a_plan_without_a_curation_asks_nothing():
    def never():
        raise AssertionError("no binding is needed")
    alone = plan_yaml(PlanStep(id="e", text="Estimate with `submit_curation`.", tool="submit_curation",
                               settings={"estimate_only": True}))
    assert costs(alone, never) == ([], alone)
    other = plan_yaml(PlanStep(id="s", text="Search with `search_sentences`.", tool="search_sentences"))
    assert costs(other, never) == ([], other)
    assert costs("not: [a plan", never) == ([], "not: [a plan")


def test_a_reused_curation_costs_nothing_and_writes_no_cap():
    entries, out = costs(plan_yaml(), priced(), Calls(server_out(reused=True, state="COMPLETED")))
    assert entries[0]["state"] == "REUSED" and "cap_usd" not in entries[0] and out == plan_yaml()


def test_the_estimate_starts_while_the_first_draft_is_reviewed():
    gate = threading.Event()
    calls = Calls(gate=gate)
    est = ce.Estimator(calls, ce.EstimateCache())
    draft = ["**Curate** — Run `submit_curation` over the corpus.", "**Read** — `verify_genes`."]
    kw = dict(tool="submit_curation", question="Which genes are haploinsufficient?", estimator=est, key_of=key_of)
    assert ce.start_early(draft, binding=lambda: free(), **kw) is False
    assert ce.start_early(["Search with `search_sentences`."], binding=lambda: priced(), **kw) is False
    assert ce.start_early(draft, binding=lambda: priced(), **kw) is True
    gate.set()
    # the card asks for the same curation: the running job is awaited, not started again
    entries, _ = ce.plan_costs(plan_yaml(), binding=lambda: priced(), wait_s=10, **kw)
    assert entries[0]["state"] == "ESTIMATE" and len(calls.args) == 1


# --- the card, under node -----------------------------------------------------------------------------------

APP_JS = Path(__file__).resolve().parents[1] / "frontend" / "console" / "app.js"
ESCAPE = r'(s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;")'
HARNESS = r"""
const vm = require("vm");
const src = require("fs").readFileSync(0, "utf8");
const escapeHtml = __ESCAPE__;
const sandbox = { state: { planDoc: null, planProblems: [], planDraftYaml: "" }, escapeHtml,
  renderMarkdown: (s) => escapeHtml(s).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>") };
const api = vm.runInNewContext(src + "\n;({ planCardHtml, planEntryHtml, planModelCostMarkdown })", sandbox);
const costs = JSON.parse(process.env.COSTS);
const agenda = ["**Search** — `search_sentences`.", "**Curate** — Run `submit_curation`.", "**Read** — `verify_genes`."];
const doc = { yaml: "plan: 1\n", steps: [{ id: "s1" }, { id: "s2", tool: "submit_curation", settings: { max_cost_usd: 0.6 } }, { id: "s3" }] };
const out = {};
out.card = api.planCardHtml(agenda, doc, [], { modelCosts: costs });
out.saved = api.planCardHtml(agenda, doc, [], { mode: "saved", modelCosts: costs });
out.entry = api.planEntryHtml(agenda, doc, { pending: true, modelCosts: costs });
out.none = api.planCardHtml(agenda, doc, []);
out.md = api.planModelCostMarkdown(costs);
console.log(JSON.stringify(out));
""".replace("__ESCAPE__", ESCAPE)


def _render(entries):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    source = APP_JS.read_text(encoding="utf-8")
    block = source[source.index("function planStepParts"):source.index("function showPlanPanel")]
    import os
    done = subprocess.run([node, "-e", HARNESS], input=block, capture_output=True, text=True, encoding="utf-8",
                          timeout=30, env={**os.environ, "COSTS": json.dumps(entries)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_card_shows_the_cost_and_the_cap_before_the_plan_is_run():
    entries, _ = costs(plan_yaml(), priced())
    out = _render(entries)
    for html in (out["card"], out["saved"]):
        assert "Model cost" in html and "claude-haiku-5-5" in html
        assert "about <strong>$0.21–$0.38</strong> (312 genes, 1,190–1,350 model calls, ~4–6 min)" in html
        assert "Running this plan approves up to <strong>$0.60</strong>" in html
        assert "<code>max_cost_usd</code> of step 2" in html and "stops when its spending reaches it" in html
    assert out["card"].index("Model cost") < out["card"].index('data-plan="approve"')
    # the chat's plan entry, whose "Run this plan" approves the same cap
    assert "plan-note model-cost" in out["entry"] and "approves up to <strong>$0.60</strong>" in out["entry"]
    assert out["entry"].index("approves up to") < out["entry"].index('data-plan="approve"')
    assert "Model cost" not in out["none"]
    assert "**Model cost**" in out["md"]                          # the approved plan's saved chat text


def test_the_card_warns_when_the_curation_would_not_start_and_says_when_it_costs_nothing():
    over, _ = costs(plan_yaml(), priced(cap=0.3))
    out = _render(over)
    assert "would not start" in out["card"] and "plan-note model-cost bad" in out["entry"]
    shared, _ = costs(plan_yaml(), free())
    out = _render(shared)
    assert "costs nothing on your API account" in out["card"] and "no cost on your API account" in out["entry"]
    failed, _ = costs(plan_yaml(), priced(), Calls({"status": "error", "error": "MCP retigene-rag: down"}))
    out = _render(failed)
    assert "No estimate before approval: MCP retigene-rag: down" in out["card"]
    assert "It stops when its spending reaches <strong>$4.00</strong> (what is left of your budget)" in out["card"]
    reused, _ = costs(plan_yaml(), priced(), Calls(server_out(reused=True, state="COMPLETED")))
    assert "reuses your earlier curation <code>haploinsufficiency-0123456789ab</code>" in _render(reused)["card"]


def test_the_card_says_the_estimate_is_not_finished_and_adds_it_when_it_comes_back():
    gate = threading.Event()
    est = ce.Estimator(Calls(gate=gate), ce.EstimateCache())
    pending, _ = ce.plan_costs(plan_yaml(), tool="submit_curation", question="q", binding=lambda: priced(cap=4.0),
                               estimator=est, key_of=key_of, wait_s=0.05, ceiling_usd=20.0)
    out = _render(pending)
    assert "<strong>Estimate not finished:</strong> no answer from HPC3 after 0 s" in out["card"]
    assert "running the plan does not wait for it" in out["card"]
    assert ("approves up to <strong>$4.00</strong> (what is left of your budget, at most $20.00 a curation)"
            in out["card"])
    assert "estimate not finished; running this plan approves up to <strong>$4.00</strong>" in out["entry"]
    gate.set()
    block = out["card"][out["card"].index("Model cost"):]
    assert "<code>max_cost_usd</code> of step 2" not in block    # the budget's cap is no step setting
    late = ce.late_entry(pending[0], est.result({}, pending[0]["estimate_key"], wait_s=5))
    out = _render([late])
    assert "about <strong>$0.21–$0.38</strong>" in out["card"]
    assert "came back after the plan was shown; the cap is now set from it." in out["card"]
    assert "approves up to <strong>$0.60</strong> (<code>max_cost_usd</code> of step 2" in out["card"]


UPDATE_HARNESS = r"""
const vm = require("vm");
const src = require("fs").readFileSync(0, "utf8");
const escapeHtml = __ESCAPE__;
const notes = [0, 1].map((i) => ({ i, removed: false, remove() { this.removed = true; } }));
const inserted = [];
notes[0].insertAdjacentHTML = (where, html) => inserted.push([where, html]);
const sub = { textContent: "old" };
const entry = { isConnected: true, querySelectorAll: (sel) => (sel === ".plan-note.model-cost" ? notes : []),
  querySelector: (sel) => (sel === ".plan-sub" ? sub : null) };
const block = { outerHTML: "old" };
const panel = { querySelector: (sel) => (sel === ".plan-model-cost" ? block : null), contains: () => false };
let drawn = 0, drafts = 0;
const sandbox = { state: { planCardEl: entry }, escapeHtml, chatVisible: () => true, saveRunOwners() {},
  document: { activeElement: null }, renderPlanPanel() { drawn += 1; }, savePlanDraft() { drafts += 1; },
  $: (id) => (id === "planPanel" ? panel : null),
  renderMarkdown: (s) => escapeHtml(s).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>") };
const api = vm.runInNewContext(src + "\n;({ updatePlanModelCosts })", sandbox);
const costs = JSON.parse(process.env.COSTS);
const c = { plan: { kind: "plan", run: "r1", modelCosts: [] }, planPending: true };
api.updatePlanModelCosts(c, { run_id: "r0", model_costs: costs });    // another run's card: left alone
const ignored = c.plan.modelCosts.length === 0 && !inserted.length;
api.updatePlanModelCosts(c, { run_id: "r1", model_costs: costs });
const first = { ignored, costs: c.plan.modelCosts, inserted: [...inserted], removed: notes.map((n) => n.removed),
                block: block.outerHTML, drawn };
// with the plan the estimate leaves: its document and steps replace the waiting one's
const plan = { yaml: "plan: 1\n# 0.6\n", steps: [{ id: "s2", tool: "submit_curation", settings: { max_cost_usd: 0.6 } }] };
c.plan.agenda = ["old text"]; c.plan.doc = { yaml: "plan: 1\n", steps: [] };
c.planShown = JSON.stringify([c.plan.agenda, c.plan.doc.yaml]);
api.updatePlanModelCosts(c, { run_id: "r1", model_costs: costs, agenda: ["new text"], plan });
const second = { doc: c.plan.doc, agenda: c.plan.agenda, base: c.planDraftBase, drawn, drafts, sub: sub.textContent,
                 shown: c.planShown === JSON.stringify([["new text"], plan.yaml]) };
// while a value is being typed on the card, the side panel is not drawn again
c.planInlineFinish = () => {}; block.outerHTML = "old";
api.updatePlanModelCosts(c, { run_id: "r1", model_costs: costs, agenda: ["new text"], plan });
console.log(JSON.stringify({ ...first, second, typing: { drawn, block: block.outerHTML } }));
""".replace("__ESCAPE__", ESCAPE)


def test_a_late_estimate_replaces_the_cards_cost_lines_where_they_are():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    late = {"step": 2, "id": "s2", "model": "claude-haiku-5-5", "metered": True, "late": True,
            **retigene.estimate_summary(server_out()), "cap_usd": 0.6, "cap_source": "estimate", "starts": True}
    source = APP_JS.read_text(encoding="utf-8")
    block = source[source.index("function planStepParts"):source.index("function showPlanPanel")]
    import os
    done = subprocess.run([node, "-e", UPDATE_HARNESS], input=block, capture_output=True, text=True,
                          encoding="utf-8", timeout=30, env={**os.environ, "COSTS": json.dumps([late])})
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["ignored"] is True and out["costs"] == [late]
    assert out["removed"] == [True, True] and out["inserted"][0][0] == "beforebegin"
    assert "plan-note model-cost" in out["inserted"][0][1] and "about $0.21–$0.38" in out["inserted"][0][1]
    assert "plan-model-cost" in out["block"] and "came back after the plan was shown" in out["block"]
    second = out["second"]
    assert second["doc"]["steps"][0]["settings"] == {"max_cost_usd": 0.6} and second["agenda"] == ["new text"]
    assert second["base"] == second["doc"]["yaml"] and second["drafts"] == 1 and second["shown"] is True
    assert "1 setting passed to the tools as written" in second["sub"]
    assert (out["drawn"], second["drawn"], out["typing"]["drawn"]) == (0, 1, 1)
    assert "plan-model-cost" in out["typing"]["block"]
    source_handler = source[source.index('case "plan_model_costs"'):][:80]
    assert "updatePlanModelCosts(c, msg)" in source_handler and '"plan_model_costs"' in source[
        source.index("const RUN_SCOPED"):source.index("const RUN_SCOPED") + 400]


def test_with_settings_changes_only_the_steps_it_names():
    text = plan_yaml()
    assert with_settings(text, {}) == text
    assert parse_plan_yaml(with_settings(text, {"nope": {"max_cost_usd": 1}})).steps[1].settings == {}
    out = with_settings(text, {"s2": {"max_cost_usd": 1.5}})
    assert [s.settings for s in parse_plan_yaml(out).steps] == [{}, {"max_cost_usd": 1.5}, {}]
    assert out.count("runs_on: hpc:literature") == 3
    gone = with_settings(out, {"s2": {"max_cost_usd": None}}, texts={"s1": "**Search** — Nothing."})
    steps = parse_plan_yaml(gone).steps                          # None takes the setting off the step
    assert [s.settings for s in steps] == [{}, {}, {}] and steps[0].text == "**Search** — Nothing."
    assert steps[1].text == parse_plan_yaml(text).steps[1].text


def test_the_gateway_finds_the_runs_curation_tool(monkeypatch):
    server = SimpleNamespace(name="retigene-rag", version="0.0.10", planner_name=lambda n: n)
    monkeypatch.setattr("aiscientist.agents.mcp_bridge.configured_servers", lambda: (server,))
    tool = SimpleNamespace(name="submit_curation")
    assert ce.curation_tool([SimpleNamespace(name="search_sentences"), tool]) == (tool, "0.0.10")
    assert ce.curation_tool([SimpleNamespace(name="search_sentences")]) is None
    monkeypatch.setattr("aiscientist.agents.mcp_bridge.configured_servers", lambda: ())
    assert ce.curation_tool([tool]) is None


def test_the_wait_is_configurable(monkeypatch):
    monkeypatch.setenv("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", "90")
    assert ce.wait_seconds() == 90
    monkeypatch.setenv("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", "soon")
    assert ce.wait_seconds() == ce.DEFAULT_WAIT_S
    monkeypatch.setenv("AISCIENTIST_STATE_DIR", "")
    assert ce.shared_cache().path is None


# --- the lab announces its first draft, so the estimate can start while the plan is reviewed -------------------


def _lab(agenda):
    from plan_turns import instruction

    from aiscientist.agents.research_harness import HarnessContext, ResearchHarness, default_catalog
    from aiscientist.agents.research_lab import LabConfig, ResearchLab

    def complete(messages):
        sys_prompt = instruction(messages)
        if "reviewing a DRAFT analysis plan" in sys_prompt:
            return json.dumps({"issues": [], "revised_agenda": []})
        if "finalizing the analysis plan" in sys_prompt:
            return json.dumps({"final_agenda": list(agenda)})
        if "Principal Investigator of a bioinformatics lab" in sys_prompt:
            return json.dumps({"agenda": list(agenda)})
        return "FINAL REPORT: done."

    finish = {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
        "name": "finish", "arguments": '{"answer": "ok"}'}}]}
    return ResearchLab(HarnessContext(decisions={}, tunnel_port=1, model="m"), LabConfig(), complete_fn=complete,
                       scientist=ResearchHarness(catalog=default_catalog(), chat_fn=lambda *_a: finish))


def test_the_lab_announces_its_first_draft_before_the_plan_is_reviewed():
    agenda = ["Assess quality with `run_scanpy_qc`", "Contrast the arms with `run_de`"]
    events: list[dict] = []
    _lab(agenda).run("Compare the arms", on_event=events.append, plan_review=lambda _k, _p: {"action": "approve"})
    kinds = [e["type"] for e in events]
    drafted = [e for e in events if e["type"] == "plan_drafted"]
    assert len(drafted) == 1 and drafted[0]["agenda"] == agenda
    assert kinds.index("plan_drafted") < kinds.index("pi_agenda")
    events.clear()
    _lab(agenda).run("Compare the arms", on_event=events.append)          # no plan review: nothing to fetch
    assert not any(e["type"] == "plan_drafted" for e in events)
