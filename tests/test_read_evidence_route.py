"""A request for the papers' passages reaches the read-evidence skill (RCHENLAB/AiScientist issue 179).

The skill ``read-evidence-with-mcp`` (the ``literature`` MCP server) was reached by neither wording of
its own question in the skill pass of 2026-11-30: the corpus wording went to retigene-rag (it says
"corpus curation"), the published-literature wording to the literature line's one-step PubMed answer.
And even a request routed to it found no protocol: five presets name the server's search tools, so
``mcp_skill_routes`` never offered its skill as a candidate. Now the gateway routes such a request to
the skill, and the planner composes the skill's guidance with the server's tools. Questions
retigene-rag answers (RCHENLAB/AiScientist issues 152, 159, 160) keep their route.
"""
from __future__ import annotations

import asyncio
import types

import pytest

pytest.importorskip("fastapi")

from aiscientist.agents import request_router as rr  # noqa: E402
from aiscientist.gateway import app as gw_app  # noqa: E402
from aiscientist.gateway.settings import HPCSettings  # noqa: E402

SKILL = "read-evidence-with-mcp"
RETIGENE_SKILL = "query-retigene-papers-with-aiscientist-mcp"

# The skill's own eval (aiscientist-skills v0.2.16, evals/mcp-literature-evidence-coverage).
EVAL = ("The literature MCP service is configured with our local paper corpus. Retrieve evidence about "
        "PRPF31 dosage sensitivity and help decide whether a few top search passages are enough or "
        "whether I need a complete corpus curation. Keep citations and coverage limits visible.")
# The two wordings typed on staging in the skill pass of 2026-11-30 (issue 179's table).
CORPUS_WORDING = ("Retrieve evidence about PRPF31 dosage sensitivity from our local paper corpus, and help "
                  "me decide whether a few top passages are enough or whether I need a complete corpus "
                  "curation. Keep citations and coverage limits visible.")
LITERATURE_WORDING = ("Search the published literature for evidence that PRPF31 retinitis pigmentosa is "
                      "caused by haploinsufficiency, and give me the citations with the passages that say so.")
READ_EVIDENCE = [EVAL, CORPUS_WORDING, LITERATURE_WORDING]

# Questions retigene-rag answers (tests/test_corpus_spec_route.py, issues 152 and 159).
B1 = "Find sentences in the RetiGene papers that state PRPF31 is haploinsufficient, with PMID and page."
B2 = "What do the RetiGene papers say about the inheritance of USH2A?"
HI_QUESTION = "What are haploinsufficient genes in RetiGene papers?"
C2 = "Use the retigene-rag server's `submit_curation` to curate the haploinsufficient genes in the RetiGene papers."
C2_NOTE = ("Do not use extract_haploinsufficient_genes. Plan one step that calls the tool submit_curation of "
           "the MCP server retigene-rag (version 0.0.2) for the haploinsufficient genes.")
TABLE_QUESTION = "Which genes does RetiGene list with autosomal dominant inheritance? Give the exact count."
RETIGENE = [B1, B2, HI_QUESTION, C2, C2_NOTE, TABLE_QUESTION, "What are haploinsufficient genes?",
            "What do the RetiGene papers say about CRX?",
            "Quote the passages of the RetiGene papers that state PRPF31 is haploinsufficient."]


# --- the word rules --------------------------------------------------------------------------------

def test_the_word_rules_read_the_issue_wordings():
    assert rr.names_literature_server(EVAL)
    assert not rr.names_literature_server(CORPUS_WORDING) and not rr.names_literature_server(LITERATURE_WORDING)
    assert all(rr.asks_for_passages(q) for q in READ_EVIDENCE)
    assert not any(rr.names_retigene(q) for q in READ_EVIDENCE)
    assert rr.names_retigene(B1) and rr.names_retigene("RetiGene's table")


@pytest.mark.parametrize("question", [
    "Use deep_literature to answer whether RPE65 dosage matters.",
    "Run search_corpus for PRPF31 haploinsufficiency.",
    "Ask the literature server about ABCA4.",
    "Answer it with PaperQA over our corpus.",
])
def test_a_request_naming_the_literature_server_or_a_tool(question):
    assert rr.names_literature_server(question)


@pytest.mark.parametrize("question", [
    "Do a literature search on ABCA4.",                 # the activity, not the tool
    "What is known about DDX41 in the retina?",
    "Find sentences in the RetiGene papers that state PRPF31 is haploinsufficient.",
])
def test_words_that_do_not_name_the_server(question):
    assert not rr.names_literature_server(question)


def test_a_request_for_the_papers_own_words():
    for q in ("Give me the verbatim text.", "Show quotes from the papers.", "Which excerpts say so?",
              "请给出原文段落", "the exact wording of the paper"):
        assert rr.asks_for_passages(q), q
    for q in ("Is there evidence that ABCA4 haploinsufficiency causes disease?",
              "What do the RetiGene papers say about CRX?", "Find sentences that state PRPF31 is HI.",
              # cell-culture passages, not a paper's
              "How does passage number change iPSC-RPE expression?", "Compare passage 5 with passage 12.",
              "Do late-passage cells lose RPE65?", "Is p10 too high a passage 10 for ARPE-19?"):
        assert not rr.asks_for_passages(q), q
    # A paper's passages next to a culture passage are still asked for.
    assert rr.asks_for_passages("Quote the passages that report passage 5 ARPE-19 losing RPE65.")


# --- the gateway's route -----------------------------------------------------------------------------

def _conn(tmp_path):
    conn = gw_app.Connection(HPCSettings(), mock=True, loop=asyncio.new_event_loop(), username="tester")
    conn.workspace = tmp_path / "tester"
    conn.status = "ready"
    conn.executor = object()
    conn.alloc = object()
    conn.selected_model = "qwen"
    conn.pushed = []
    conn.push = lambda payload, **kw: conn.pushed.append(payload)
    gw_app.CONNECTIONS[conn.id] = conn
    return conn


def _dispatch(conn, question):
    req = gw_app.LabRequest(connection_id=conn.id, conversation_id="conv-1", question=question, route="auto")
    asyncio.run(gw_app._dispatch_lab(conn, gw_app._fixed_run_options(req)))


def _wire(monkeypatch, *, evidence=True, retigene=True):
    """Both servers offered (as on production), the lines replaced by recorders. The model reads every
    question that names the corpus as one fact (as it read the corpus wording on staging 11-30) and
    routes every other request to the literature line."""
    seen: list = []
    reqs: list = []

    async def lab(c, req, **kw):
        seen.append(("lab", req.question))
        reqs.append(req)

    async def literature(c, req, r=None, **kw):
        seen.append(("literature", req.question))

    async def offer(c, req):
        seen.append(("offer", req.question))
        return req

    def curation(c, question, **kw):
        seen.append(("curation", question))

    monkeypatch.setattr(gw_app, "_read_evidence_offered", lambda c: evidence)
    monkeypatch.setattr(gw_app, "_gene_table_lookups_offered", lambda c: retigene)
    monkeypatch.setattr(gw_app, "_corpus_ask", lambda c, q: rr.CorpusAsk(
        rr.LIST if q == HI_QUESTION else rr.FACT, "haploinsufficiency", "haploinsufficiency", 0.9, "model"))
    monkeypatch.setattr(gw_app, "_run_lab", lab)
    monkeypatch.setattr(gw_app, "_run_literature", literature)
    monkeypatch.setattr(gw_app, "_offer_unattached_data", offer)
    monkeypatch.setattr(gw_app, "_corpus_curation", curation)
    monkeypatch.setattr(gw_app, "_route_request",
                        lambda c, req, prior="": rr.Route(rr.LITERATURE, 0.9, "papers", "model"))
    return seen, reqs


@pytest.mark.parametrize("question", READ_EVIDENCE)
def test_both_wordings_are_planned_with_the_read_evidence_skill(tmp_path, monkeypatch, question):
    conn = _conn(tmp_path)
    seen, reqs = _wire(monkeypatch)
    _dispatch(conn, question)
    # The planner, with the skill the registry pairs with the literature server: no literature line,
    # no curation of the corpus, no question about a dataset.
    assert seen == [("lab", question)]
    assert reqs[0]._route_skill == SKILL
    said = [str(p.get("text") or "") for p in conn.pushed]
    assert not any("Routed to literature" in t for t in said)


@pytest.mark.parametrize("question", RETIGENE)
def test_retigene_questions_keep_retigene_rag(tmp_path, monkeypatch, question):
    conn = _conn(tmp_path)
    seen, reqs = _wire(monkeypatch)
    _dispatch(conn, question)
    assert seen == [("lab", question)] and reqs[0]._route_skill == RETIGENE_SKILL


@pytest.mark.parametrize("question", [
    "Is there evidence that ABCA4 haploinsufficiency causes disease?",   # no passages asked for
    "What is known about DDX41 in the retina?",
])
def test_a_general_question_stays_the_literature_line(tmp_path, monkeypatch, question):
    conn = _conn(tmp_path)
    seen, _ = _wire(monkeypatch)
    _dispatch(conn, question)
    assert seen == [("curation", question), ("literature", question)]


def test_without_the_literature_server_the_routes_are_as_before(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    seen, reqs = _wire(monkeypatch, evidence=False)
    _dispatch(conn, LITERATURE_WORDING)
    _dispatch(conn, CORPUS_WORDING)
    assert seen == [("curation", LITERATURE_WORDING), ("literature", LITERATURE_WORDING), ("lab", CORPUS_WORDING)]
    assert reqs[0]._route_skill == RETIGENE_SKILL


def test_the_route_says_why_and_leaves_lists_data_and_retigene_alone(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    monkeypatch.setattr(gw_app, "_read_evidence_offered", lambda c: True)
    assert gw_app._read_evidence_route(conn, EVAL).startswith("names the literature server")
    for q in (CORPUS_WORDING, LITERATURE_WORDING):
        assert gw_app._read_evidence_route(conn, q).startswith("asks for the papers' own passages")
    for q in [*RETIGENE,
              "Which genes do the papers report as haploinsufficient? Quote the passages.",   # a gene list
              "Quote the passages that support the markers in my dataset.",                   # the user's data
              "Is there evidence that ABCA4 haploinsufficiency causes disease?", ""]:
        assert gw_app._read_evidence_route(conn, q) == "", q


def test_the_route_needs_the_server_its_pinned_skill_and_hpc3(tmp_path, monkeypatch):
    from aiscientist.agents import skills
    from aiscientist.gateway import literature_mcp
    server = types.SimpleNamespace(name="literature", skill=SKILL, image="docker://img@sha256:1")
    pinned = {"image": server.image}
    monkeypatch.setattr(literature_mcp, "registered_server", lambda: server)
    monkeypatch.setattr(skills, "get_skill",
                        lambda name, *a, **k: types.SimpleNamespace(image=pinned["image"]) if name == SKILL else None)
    conn = types.SimpleNamespace(executor=object(), mock=False)
    assert gw_app._read_evidence_offered(conn) is True
    assert gw_app._read_evidence_skill() == SKILL
    pinned["image"] = "docker://other@sha256:2"          # the pinned skill names another image
    assert gw_app._read_evidence_offered(conn) is False
    pinned["image"] = server.image
    assert gw_app._read_evidence_offered(types.SimpleNamespace(executor=None, mock=False)) is False
    assert gw_app._read_evidence_offered(types.SimpleNamespace(executor=object(), mock=True)) is False
    monkeypatch.setattr(literature_mcp, "registered_server", lambda: None)
    assert gw_app._read_evidence_offered(conn) is False and gw_app._read_evidence_skill() == ""


def test_the_registry_pairs_the_literature_server_with_the_skill():
    # The route names the skill the registry row gives (mcp_servers.json), not a copy of the name.
    assert gw_app._read_evidence_skill() == SKILL


# --- the planner ---------------------------------------------------------------------------------------

LITERATURE_TOOLS = ("mcp_literature_search", "mcp_search_corpus", "mcp_deep_literature",
                    "mcp_extract_haploinsufficient_genes", "mcp_literature_job_status")
SUMMARY = ("Search citations, retrieve local corpus passages, answer with PaperQA or curate grounded gene "
           "evidence through an already configured literature MCP service.")


@pytest.fixture
def literature_skill(monkeypatch):
    """The real registry (mcp_servers.json, the literature server's pinned tools file), with the
    pinned skills release's read-evidence skill (not installed in the test environment)."""
    from aiscientist.agents import skills
    skill = types.SimpleNamespace(name=SKILL, category="literature", summary=SUMMARY)
    monkeypatch.setattr(skills, "get_skill", lambda name, *a, **k: skill if name == SKILL else None)
    return skill


def test_the_routed_skill_is_a_candidate_although_presets_name_its_tools(literature_skill):
    from aiscientist.agents.mcp_skill_routes import skill_pipelines
    from aiscientist.agents.preset_pipelines import PIPELINES
    library = tuple(PIPELINES.values())
    # The presets name mcp_literature_search / mcp_deep_literature: unrouted, no second protocol.
    assert {"mcp_literature_search", "mcp_deep_literature"} & {t for p in library for t in p.tools}
    usable = frozenset({*LITERATURE_TOOLS, "run_code"})
    assert SKILL not in [p.key for p in skill_pipelines(library, usable, {})]
    got = [p for p in skill_pipelines(library, usable, {"mcp_search_corpus": "Retrieve verbatim passages."},
                                      routed=SKILL) if p.key == SKILL]
    assert len(got) == 1 and got[0].tools == LITERATURE_TOOLS
    assert "Protocol from the skill `read-evidence-with-mcp` (MCP server `literature`)" in got[0].prompt
    assert "- `mcp_search_corpus`: Retrieve verbatim passages." in got[0].prompt
    # Routed elsewhere (retigene-rag): the literature skill stays out.
    assert SKILL not in [p.key for p in skill_pipelines(library, usable, {}, routed=RETIGENE_SKILL)]


def _lab(route_skill):
    from aiscientist.agents.preset_pipelines import PIPELINES
    from aiscientist.agents.research_harness import HarnessContext, HarnessTool, ResearchHarness
    from aiscientist.agents.research_lab import LabConfig, ResearchLab
    tools = [HarnessTool(n, f"{n} description.", {"type": "object", "properties": {}},
                         lambda a, c: {"status": "ok"}, category="analysis")
             for n in (*LITERATURE_TOOLS, "run_code")]
    ctx = HarnessContext(decisions={}, tunnel_port=1, model="m")
    config = LabConfig(skill_library=tuple(PIPELINES.values()), route_skill=route_skill, mode="auto")
    return ResearchLab(ctx, config, complete_fn=lambda m: "none",
                       scientist=ResearchHarness(catalog=tools, chat_fn=lambda m, t: {"content": "", "tool_calls": []}))


def test_the_planner_composes_the_routed_read_evidence_skill(literature_skill):
    lab = _lab(SKILL)
    events: list = []
    chosen = lab._routed_pipeline(events.append)
    assert chosen is not None and chosen.key == SKILL and chosen.tools == LITERATURE_TOOLS
    assert events == [{"type": "skill_selected", "key": SKILL, "label": SUMMARY, "reason": "route"}]
    # Unrouted, the model chooses among the presets as before: the literature skill is not offered.
    assert SKILL not in [p.key for p in _lab("")._router_library()]


@pytest.mark.parametrize("question", [CORPUS_WORDING, LITERATURE_WORDING])
def test_the_plan_is_drafted_with_the_skills_guidance(literature_skill, monkeypatch, question):
    from aiscientist.agents.research_lab import LabResult
    lab = _lab(SKILL)
    drafted: dict = {}

    def plan(*a, **k):
        drafted["guidance"] = lab._guidance
        return ("agenda", ["Retrieve the passages"])

    monkeypatch.setattr(lab, "_pi_plan", plan)
    monkeypatch.setattr(lab, "_run_loop", lambda q, ag, emit, *a, **k: LabResult(q, ag, [], True, len(ag), "done"))
    events: list = []
    lab.run(question, on_event=events.append)
    # One scientist (the route chose the protocol), the skill loaded with the server's tools, and
    # its guidance is what the plan is drafted from.
    assert {"type": "mode_selected", "mode": "single", "reason": "routed"} in events
    loaded = next(e for e in events if e.get("type") == "skills_loaded")
    assert [(s["key"], tuple(s["tools"])) for s in loaded["skills"]] == [(SKILL, LITERATURE_TOOLS)]
    assert "Protocol from the skill `read-evidence-with-mcp`" in drafted["guidance"]
    assert "`mcp_search_corpus`" in drafted["guidance"] and "do not plan `run_code`" in drafted["guidance"]
