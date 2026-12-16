"""Whose cap a RetiGene curation is approved with (RCHENLAB/AiScientist#179).

On staging the planner wrote ``max_cost_usd: 1.0`` into the curation's step on its own, twice out of two plans, and
that number won over the cap set from the estimate ($0.55). These tests hold the rule: the estimate sets the
cap unless the user did, in the request, in a reply or on the plan card; an estimate that comes back after the
card follows the same rule; and the step's text says the cap that applies. The second half runs the real
gateway (draft, card, edit, reply, approval) with scripted models and an offline estimate.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest

from aiscientist.agents.plan_doc import PlanDoc, PlanStep, dump_plan_yaml, parse_plan_yaml
from aiscientist.gateway import curation_estimate as ce
from aiscientist.gateway import mcp_model_relay, saved_plans
from aiscientist.gateway.curation_cap import UserCaps, restate, stated_caps

# The staging run's step text (run 12a5c34113b8), and the estimate it had: $0.218-$0.354, so a cap of $0.55.
TEXT = ("**Corpus-wide haploinsufficiency curation** — Run `submit_curation` over the corpus. Expect about 300 genes, "
        "4-5 minutes and roughly $0.30 with Claude Haiku (the tool's estimate). The run is capped at $1.00: it refuses "
        "to start if its upper cost estimate exceeds that cap.")
ESTIMATE = {"genes": 257, "sentences": 554, "calls": [592, 669], "cost_usd": [0.218, 0.354], "minutes": [1.9, 3.5]}
OUT = {"status": "ok", "result": {"curation_id": "haploinsufficiency-a9c3b2ff411d", "estimate": ESTIMATE}}


def step(cap=1.0, text=TEXT, sid="s1"):
    return PlanStep(id=sid, text=text, tool="submit_curation", settings={} if cap is None else {"max_cost_usd": cap})


def doc(*steps):
    return dump_plan_yaml(PlanDoc("List every haploinsufficient gene.", steps or (step(),)))


def priced(cap=20.0):
    return mcp_model_relay.Binding(complete=None, model="claude-haiku-5-5", metered=True, rates=(1.0, 5.0), cap=cap)


def costs(text, user=None, *, out=OUT, cap=20.0):
    [entry], plan = ce.plan_costs(
        text, tool="submit_curation", question="q", binding=lambda: priced(cap), wait_s=5,
        estimator=ce.Estimator(lambda args: out, ce.EstimateCache()), key_of=lambda a, b: "k", user=user)
    [s] = parse_plan_yaml(plan).steps
    return entry, s


# --- what the user's words state --------------------------------------------------------------------------


@pytest.mark.parametrize("words, caps", [
    ("List every gene, spend at most $0.80", [0.8]), ("cap it at 1 USD", [1.0]), ("a $2 limit, please", [2.0]),
    ("run it with max_cost_usd=0.5", [0.5]), ("Set `max_cost_usd` to 0.8.", [0.8]), ("Keep it under 50 cents", [0.5]),
    ("raise the cap from $1 to $3", [3.0]), ("It cost $0.35 last time, so cap it at $1", [1.0]),
    ("Don't spend more than US$2.", [2.0]), ("花费上限 0.8 美元", [0.8]), ("控制在 1 美元以内", [1.0]),
    ("no more than $1,000", [1000.0]),
    # no cap: no amount, an amount that was only spent, numbers of other things
    ("List every haploinsufficient gene.", []), ("It cost $0.35 last time.", []), ("genes in at most 5 papers", []),
    ("a $0 cap", []), ("", [])])
def test_the_amounts_a_users_words_set_as_a_cap(words, caps):
    assert stated_caps(words) == caps


@pytest.mark.parametrize("text, said", [
    (TEXT, TEXT.replace("$1.00", "$0.55")),
    # the second staging plan (run fc979ee2fc6c), after the user's edit on the card: "A cost cap of $0"
    ("Expect roughly $0.30. A cost cap of $0 (max_cost_usd) refuses the run if the estimate's upper bound exceeds it.",
     "Expect roughly $0.30. A cost cap of $0.55 (max_cost_usd) refuses the run if the estimate's upper bound exceeds it."),
    ("Run `submit_curation(max_cost_usd=1.0)`; it spends at most $1.00, by the estimate up to $0.35.",
     "Run `submit_curation(max_cost_usd=0.55)`; it spends at most $0.55, by the estimate up to $0.35."),
    ("Run `submit_curation`.", "Run `submit_curation`.")])
def test_a_steps_text_says_the_cap_that_applies_and_keeps_its_other_amounts(text, said):
    assert restate(text, 0.55, was=1.0) == said
    assert restate(said, 0.55, was=1.0) == said


# The step text of the staging plan of 12-15 (run 3064d7f621e3): the request named no amount, the card's cap
# was $0.55 from the estimate, and the text said there was none.
NO_CAP = ("Estimate only is off and no cost cap is set, since the user named none; the expected scale is about "
          "300 genes, 4-5 minutes and about $0.30 with Claude Haiku, and the run goes ahead once started.")


@pytest.mark.parametrize("text, said", [
    (NO_CAP, NO_CAP.replace("no cost cap is set, since the user named none", "a cost cap of $0.55 is set")),
    ("No cap is set because the user did not name one.", "A cap of $0.55 is set."),
    ("It runs with no spending cap (the user named none).", "It runs with a spending cap of $0.55."),
    ("It runs without a cost cap.", "It runs with a cost cap of $0.55."),
    ("`max_cost_usd` is not set, since the user named no amount.", "The cost cap is $0.55."),
    ("Run it; max_cost_usd stays unset.", "Run it; the cost cap stays $0.55."),
    # what is no cost cap stays as written
    ("Read every page, with no limit on the number of genes.", "Read every page, with no limit on the number of genes."),
    ("There is no cap on the number of pages it reads.", "There is no cap on the number of pages it reads.")])
def test_a_step_that_says_no_cap_is_set_states_the_cap_that_applies(text, said):
    assert restate(text, 0.55) == said
    assert restate(said, 0.55) == said
    assert restate(said, 0.8) == said.replace("$0.55", "$0.80")     # a later change of the cap follows it


@pytest.mark.parametrize("user, shown", [(None, "$0.55"), (UserCaps(request="at most $0.80"), "$0.80")])
def test_the_card_never_says_no_cap_is_set_when_the_plan_sets_one(user, shown):
    entry, s = costs(doc(step(None, text=NO_CAP)), user)
    assert entry["cap_usd"] == float(shown[1:]) and s.settings == {"max_cost_usd": float(shown[1:])}
    assert "no cost cap" not in s.text and f"a cost cap of {shown} is set;" in s.text


# --- whose cap counts ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("user", [None, UserCaps(request="List every haploinsufficient gene.")])
def test_a_cap_the_planner_wrote_on_its_own_does_not_count(user):
    entry, s = costs(doc(), user)
    assert (entry["cap_usd"], entry["cap_source"], entry["starts"]) == (0.55, "estimate", True)
    assert "user_cap_usd" not in entry
    assert s.settings == {"max_cost_usd": 0.55} and s.text == TEXT.replace("$1.00", "$0.55")


def test_a_cap_in_the_users_request_wins_whatever_the_planner_wrote():
    user = UserCaps(request="List every haploinsufficient gene, for at most $0.80.")
    for written in (1.0, 0.8, None):
        entry, s = costs(doc(step(written)), user)
        assert (entry["cap_usd"], entry["cap_source"], entry["user_cap_usd"]) == (0.8, "user", 0.8)
        assert s.settings == {"max_cost_usd": 0.8} and "capped at $0.80" in s.text
    entry, s = costs(doc(), user, cap=0.6)                       # less than that is left of the budget
    assert (entry["cap_usd"], entry["user_cap_usd"], s.settings) == (0.6, 0.8, {"max_cost_usd": 0.8})
    entry, _ = costs(doc(), UserCaps(request="at most $0.20"))   # too low for the estimate: the card warns
    assert (entry["cap_usd"], entry["starts"]) == (0.2, False)


def test_a_value_changed_on_the_card_wins_and_zero_hands_the_cap_back_to_the_estimate():
    before = doc(step(0.55))
    shown = ({"id": "s1", "cap_usd": 0.55, "cap_source": "estimate"},)
    edited = doc(step(2.0))
    entry, s = costs(edited, UserCaps(before=before, costs=shown, edited=edited))
    assert (entry["cap_usd"], entry["cap_source"]) == (2.0, "user") and s.settings == {"max_cost_usd": 2.0}
    # it stays the user's on later versions, whatever else is changed and whatever the reviser writes
    kept = (entry,)
    for later in (edited, doc(step(5.0)), doc(step(None))):
        entry, s = costs(later, UserCaps(before=edited, costs=kept, change="drop the last step"))
        assert (entry["cap_usd"], entry["cap_source"]) == (2.0, "user") and s.settings == {"max_cost_usd": 2.0}
    zero = doc(step(0.0))
    entry, s = costs(zero, UserCaps(before=edited, costs=kept, edited=zero))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.55, "estimate") and s.settings == {"max_cost_usd": 0.55}
    # an edit of another field sends the estimate's cap back as it was: still not the user's
    entry, _ = costs(before, UserCaps(before=before, costs=shown, edited=before))
    assert entry["cap_source"] == "estimate"


def test_a_reply_about_the_cap_wins_and_one_about_anything_else_does_not():
    before, shown = doc(step(0.55)), ({"id": "s1", "cap_usd": 0.55, "cap_source": "estimate"},)
    entry, _ = costs(doc(step(0.8)), UserCaps(before=before, costs=shown, change="cap it at $0.80"))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.8, "user")
    entry, _ = costs(doc(step(0.28)), UserCaps(before=before, costs=shown, change="halve the cap"))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.28, "user")
    entry, _ = costs(doc(step(3.0)), UserCaps(before=before, costs=shown, change="also read the B genes"))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.55, "estimate")
    mine = ({"id": "s1", "cap_usd": 0.8, "cap_source": "user", "user_cap_usd": 0.8},)
    entry, _ = costs(doc(step(None)), UserCaps(before=doc(step(0.8)), costs=mine, change="remove the cap"))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.55, "estimate")
    # a plan drafted anew gives the step another id: the user's cap goes with it
    entry, _ = costs(doc(step(1.0, sid="s9")), UserCaps(before=doc(step(0.8)), costs=mine, change="start over"))
    assert (entry["cap_usd"], entry["cap_source"]) == (0.8, "user")


def test_without_an_estimate_the_planners_cap_does_not_count_either():
    failed = {"status": "error", "error": "MCP retigene-rag: down"}
    entry, s = costs(doc(), out=failed)
    assert (entry["state"], entry["cap_usd"], entry["cap_source"]) == ("ERROR", 20.0, "budget")
    assert s.settings == {} and "capped at $20.00" in s.text      # the run applies the budget's cap itself
    entry, s = costs(doc(), UserCaps(request="at most $0.80"), out=failed)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.8, "user") and s.settings == {"max_cost_usd": 0.8}


def test_a_step_that_says_at_most_is_restated_while_the_estimate_is_out_and_when_it_comes_back():
    text = "**Curate** — Run `submit_curation`; it spends at most $1.00, by the estimate up to $0.35."
    gate = threading.Event()
    est = ce.Estimator(lambda args: (gate.wait(5), OUT)[1], ce.EstimateCache())
    entries, plan = ce.plan_costs(doc(step(text=text)), tool="submit_curation", question="q", binding=lambda: priced(),
                                  wait_s=0.05, estimator=est, key_of=lambda a, b: "k", user=UserCaps())
    assert entries[0]["state"] == "PENDING"
    assert parse_plan_yaml(plan).steps[0].text == text.replace("$1.00", "$20.00")
    gate.set()
    card, filled = ce.fill_card({"model_costs": entries}, plan, "k", est.result({}, "k", wait_s=5))
    assert card["model_costs"][0]["cap_usd"] == 0.55
    assert parse_plan_yaml(filled).steps[0].text == text.replace("$1.00", "$0.55")
    # the same when the plan is changed while the estimate is out, and is back by the next card
    _, again = ce.plan_costs(plan, tool="submit_curation", question="q", binding=lambda: priced(), wait_s=5, estimator=est,
                             key_of=lambda a, b: "k", user=UserCaps(before=plan, costs=tuple(entries), change="x"))
    assert parse_plan_yaml(again).steps[0].text == text.replace("$1.00", "$0.55")


# --- the gateway: draft, card, edit, reply, late estimate, approval -------------------------------------------


@pytest.fixture
def curation(lab_gateway, monkeypatch):
    """``lab_gateway`` with a plan of one curation step: the PI writes $1.00 as its cap, as on staging."""
    from aiscientist.agents import registry, research_lab
    from aiscientist.agents.research_harness import HarnessTool
    from aiscientist.gateway import app as gw

    env = SimpleNamespace(gw=gw, base=lab_gateway, ran=[], estimates=0, gate=threading.Event(), reading=None, ops=None)
    env.gate.set()

    def tool(args, ctx):
        if args.get("estimate_only"):
            env.estimates += 1
            env.gate.wait(10)
            return OUT
        env.ran.append(dict(args))
        return {"status": "ok"}

    catalog = [HarnessTool("submit_curation", "Curate", {"type": "object", "properties": {
        "question": {"type": "string"}, "max_cost_usd": {"type": "number"}, "estimate_only": {"type": "boolean"}}}, tool,
        provider={"provider": "mcp", "server": "retigene-rag", "version": "0.0.12"})]

    def complete(messages, **kwargs):
        from plan_turns import instruction
        system = instruction(messages)
        if "filling in a form" in system:
            return '[{"step":1,"settings":{"max_cost_usd":1.0}}]'
        if '"lookup"' in system:
            return json.dumps({"parts": env.reading})
        if '{"ops"' in system:
            return json.dumps({"ops": env.ops})
        if "Principal Investigator of a bioinformatics lab" in system:
            return json.dumps({"agenda": [TEXT]})
        if "scientific Critic" in system:
            return '{"verdict":"accept","score":0.9,"critique":"ok"}'
        return "Report."

    def scientist_chat(messages, tools, **kwargs):
        done = any(m.get("role") == "tool" for m in messages)
        return {"content": "", "tool_calls": [{"id": "t", "type": "function", "function": {
            "name": "finish" if done else "submit_curation",
            "arguments": json.dumps({"answer": "done"} if done else {"question": "q", "max_cost_usd": 5})}}]}

    monkeypatch.setattr(registry, "build_scientist_catalog", lambda **kw: catalog)
    research_lab._known_tool_names.cache_clear()
    monkeypatch.setattr(gw, "_lab_llm", lambda c: SimpleNamespace(
        complete_fn=complete, scientist_chat=scientist_chat, model="offline", label="offline", count_tokens=None,
        scientist_remote=False, lab_role_remote=False, shared_endpoint=False, context_window=None))
    monkeypatch.setattr(gw, "_retigene_relay_binding", lambda conn: priced())
    monkeypatch.setattr(ce, "curation_tool", lambda cat: (next(t for t in cat if t.name == "submit_curation"), "0.0.12"))
    monkeypatch.setattr(ce, "_BOARD", ce.JobBoard())
    cache = ce.EstimateCache()
    monkeypatch.setattr(ce, "shared_cache", lambda: cache)
    yield env
    env.gate.set()
    research_lab._known_tool_names.cache_clear()


def show(env, question="List every haploinsufficient gene."):
    conn = env.base.connection()
    asyncio.run(env.gw._run_lab(conn, env.gw.LabRequest(
        connection_id=conn.id, question=question, conversation_id="chat", plan_mode=True, mode="single",
        planner="linear")))
    rid, art, _, _ = env.gw._find_saved_plan(conn, None, "chat")
    return conn, rid, art


def answer(env, conn, action, **kwargs):
    from starlette.requests import Request

    async def run():
        reply = await env.gw.lab_plan_review(env.gw.PlanReviewRequest(
            connection_id=conn.id, action=action, conversation_id="chat", **kwargs),
            Request({"type": "http", "headers": []}))
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if tasks:
            await asyncio.gather(*tasks)
        assert reply.status_code == 200, reply.body
    asyncio.run(run())


def waiting(env, art):
    """The card and the step it approves: the saved plan, its card and its readable copy agree."""
    current = saved_plans.load(art)
    [entry] = current["prompt"]["model_costs"]
    [s] = parse_plan_yaml(current["yaml"]).steps
    card = saved_plans.build_prompt(art)
    assert card["agenda"] == [s.text] == current["payload"]
    assert s.text in (art / "report" / "plan.md").read_text(encoding="utf-8")
    return entry, s


def with_cap(art, value):
    """The plan document as the console sends it when its ``max_cost_usd`` is changed on the card."""
    text = saved_plans.load(art)["yaml"]
    old = parse_plan_yaml(text).steps[0].settings["max_cost_usd"]
    assert text.count(f"max_cost_usd: {old}\n") == 1
    return text.replace(f"max_cost_usd: {old}\n", f"max_cost_usd: {value}\n")


def test_the_gateways_card_sets_the_cap_from_the_estimate_and_the_run_is_held_to_it(curation):
    conn, rid, art = show(curation)
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.55, "estimate")
    assert s.settings["max_cost_usd"] == 0.55 and "capped at $0.55" in s.text and "$1.00" not in s.text
    state = json.loads((art / "process" / "run_state.json").read_text(encoding="utf-8"))
    assert state["agenda"] == [s.text]
    answer(curation, conn, "approve")
    assert curation.ran and curation.ran[0]["max_cost_usd"] == 0.55       # the model asked for 5
    assert curation.estimates == 1


def test_the_gateway_keeps_a_cap_the_request_names(curation):
    _, _, art = show(curation, "List every haploinsufficient gene. Spend at most $0.80.")
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.8, "user")
    assert s.settings["max_cost_usd"] == 0.8 and "capped at $0.80" in s.text


def test_the_gateway_keeps_a_cap_set_on_the_card_and_restates_the_step(curation):
    conn, rid, art = show(curation)
    answer(curation, conn, "edit", plan_yaml=with_cap(art, 0.9))
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.9, "user") and s.settings["max_cost_usd"] == 0.9
    assert "capped at $0.9" in s.text and "$0.55" not in s.text
    # a question leaves it alone; a change of something else keeps it; 0 gives the cap back to the estimate
    curation.reading = [{"kind": "question", "text": "Why is the cap $0.90?"}]
    answer(curation, conn, "revise", feedback="Why is the cap $0.90?")
    assert waiting(curation, art)[0]["cap_source"] == "user"
    curation.reading = [{"kind": "change", "text": "Ask about dominant genes."}]
    curation.ops = [{"op": "change", "step": "s1", "settings": {"question": "dominant genes", "max_cost_usd": 3}}]
    answer(curation, conn, "revise", feedback="Ask about dominant genes.")
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.9, "user") and s.settings["question"] == "dominant genes"
    answer(curation, conn, "edit", plan_yaml=with_cap(art, 0))
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.55, "estimate") and s.settings["max_cost_usd"] == 0.55
    assert "capped at $0.55" in s.text                                     # staging: "A cost cap of $0"
    assert curation.estimates == 1


def test_the_gateway_takes_a_cap_from_a_reply_and_not_from_a_question(curation):
    conn, rid, art = show(curation)
    curation.reading = [{"kind": "question", "text": "Could it cost up to $2?"}]
    answer(curation, conn, "revise", feedback="Could it cost up to $2?")
    assert waiting(curation, art)[0]["cap_source"] == "estimate"
    curation.reading = [{"kind": "change", "text": "Cap it at $0.40."}]
    curation.ops = [{"op": "change", "step": "s1", "settings": {"max_cost_usd": 0.4}}]
    answer(curation, conn, "revise", feedback="Cap it at $0.40.")
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"], entry["starts"]) == (0.4, "user", True)
    assert s.settings["max_cost_usd"] == 0.4 and "capped at $0.4" in s.text


def late(env, art):
    """Let the held estimate come back once the card waits, and wait for it on the card."""
    entry, s = waiting(env, art)
    assert entry["state"] == "PENDING"
    env.gate.set()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if saved_plans.load(art)["prompt"]["model_costs"][0]["state"] == "ESTIMATE":
            time.sleep(0.1)                                       # its readable copy is written right after
            break
        time.sleep(0.02)
    return entry, s


def test_an_estimate_that_comes_back_after_the_card_sets_the_cap_by_the_same_rule(curation, monkeypatch):
    monkeypatch.setenv("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", "0.1")
    curation.gate.clear()
    conn, rid, art = show(curation)
    pushed = []
    publish = conn._publish
    monkeypatch.setattr(conn, "_publish", lambda payload: (pushed.append(payload), publish(payload)))
    entry, s = late(curation, art)
    # until then: what is left of the budget, not the planner's $1.00
    assert (entry["cap_usd"], entry["cap_source"]) == (20.0, "budget")
    assert "max_cost_usd" not in s.settings and "capped at $20.00" in s.text
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"], entry["late"]) == (0.55, "estimate", True)
    assert s.settings["max_cost_usd"] == 0.55 and "capped at $0.55" in s.text
    assert saved_plans.load(art)["version"] == 1
    [msg] = [m for m in pushed if m.get("type") == "plan_model_costs"]     # the card on screen gets the plan too
    assert msg["run_id"] == rid and msg["agenda"] == [s.text]
    assert msg["plan"]["yaml"] == saved_plans.load(art)["yaml"] and msg["model_costs"] == [entry]
    answer(curation, conn, "approve")
    assert curation.ran[0]["max_cost_usd"] == 0.55


def test_an_estimate_that_comes_back_later_leaves_the_users_cap(curation, monkeypatch):
    monkeypatch.setenv("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", "0.1")
    curation.gate.clear()
    _, _, art = show(curation, "List every haploinsufficient gene, at most $0.80.")
    entry, _ = late(curation, art)
    assert (entry["cap_usd"], entry["cap_source"]) == (0.8, "user")
    entry, s = waiting(curation, art)
    assert (entry["cap_usd"], entry["cap_source"], entry["starts"]) == (0.8, "user", True)
    assert s.settings["max_cost_usd"] == 0.8 and "capped at $0.80" in s.text
