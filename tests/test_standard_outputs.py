"""A skill's standard outputs are planned with the result they come from.

Jin Li, 2026-11-30, after the dry-lab meeting: "the generated plan didn't include all the figures
shown in the skill". "Check marker gene expression in this dataset?" on an atlas planned the dot plot
only and put the violin and UMAP feature plots under "not in this plan because you did not ask for
it"; on staging the skill's own example, "Show LRAT across retinal cell types", did the same. The
request sets how much is planned, but a request of this kind asks for the set the skill delivers, so
the server row declares it (``mcp_servers.json`` ``outputs``) and a plan that computes the result
gets a step for each.

The same pass found team-mode plans that name a registered analysis tool by its server's own name
(`run_clustering` for `mcp_run_clustering`): no catalog tool matched those steps, and the plan card
said "No skill assigned" on every one of them.
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from aiscientist.agents import mcp_bridge as bridge
from aiscientist.agents.research_harness import HarnessContext, HarnessTool, ResearchHarness
from aiscientist.agents.research_lab import LabConfig, ResearchLab, _PI_SYSTEM, _PLAN_REVIEW_CRITIC_SYSTEM
from aiscientist.agents.research_lab.tooling import (
    check_plan_tooling, complete_standard_outputs, fold_companions, later_without, retick_names, retick_tools,
    standard_step_turns,
)
from tests.test_mcp_bridge import SCHEMA, write_config

_ATLAS = ["resolve_genes", "submit_query", "query_status", "get_summary", "plot_dotplot",
          "plot_violin", "plot_featureplot", "atlas_write_report", "atlas_list_queries"]
# The first plan of Jin's run ae904d01bf51 (v0.4.25), shortened.
_JIN = ["**Resolve marker symbols** — Map the lens markers to atlas genes with `resolve_genes`.",
        "**Stream marker counts** — Start a query with `submit_query` on the resolved markers.",
        "**Track the job** — Poll `query_status` until the query reaches COMPLETED.",
        "**Marker expression per cell type** — `get_summary` at the cell-type level.",
        "**Marker dot plot** — Draw the markers as a dot plot with `plot_dotplot`."]
_REPORT = "**Report** — Write the report of the results with `atlas_write_report`."


def _groups():
    return bridge.standard_outputs()


# --- the catalog -----------------------------------------------------------------------------------

def test_the_atlas_row_declares_its_figures_and_table_as_the_outputs_of_a_query():
    atlas, = [g for g in _groups() if g.skill == "explore-atlas-expression-with-aiscientist-mcp"]
    assert atlas.after == "submit_query"
    assert [tool for tool, _, _ in atlas.steps] == [
        "get_summary", "plot_dotplot", "plot_violin", "plot_featureplot"]
    # The report is not one of them: it is written when asked for (RCHENLAB/AiScientist#102).
    assert "atlas_write_report" not in atlas.tools and "submit_query" in atlas.tools


def test_the_server_note_names_the_outputs_for_the_planner():
    server, = [s for s in bridge.configured_servers() if s.name == "atlas-expression-exploration"]
    note = bridge.outputs_note(server)
    assert "a plan that runs `submit_query` also runs `get_summary`, `plot_dotplot`, `plot_violin` " \
           "and `plot_featureplot`" in note
    assert "unless the user ruled one out" in note
    assert bridge.outputs_note(SimpleNamespace(outputs_after="")) == ""


def _two_tools():
    return [{"name": "check", "description": "Check a table without changing it.",
             "inputSchema": copy.deepcopy(SCHEMA)},
            {"name": "plot", "description": "Draw the table. Writes a PNG.",
             "inputSchema": copy.deepcopy(SCHEMA)}]


def test_a_server_row_declares_outputs_by_wire_name_and_the_planner_reads_planner_names(
        tmp_path, monkeypatch):
    config = write_config(tmp_path, entries=_two_tools(), overrides={
        "outputs": {"after": "check", "steps": {"plot": "Table   plot"}}})
    monkeypatch.setenv("AISCIENTIST_MCP_CONFIG", str(config))
    server, = bridge.configured_servers()
    assert (server.outputs_after, server.outputs) == ("check", (("plot", "Table plot"),))
    group, = bridge.standard_outputs()
    assert group.after == "tables_check"
    assert group.steps == (("tables_plot", "Table plot", "Draw the table. Writes a PNG."),)
    assert group.tools == {"tables_check", "tables_plot"} and group.skill == "check-table"


def test_a_row_can_place_its_steps_right_after_the_result(tmp_path, monkeypatch):
    config = write_config(tmp_path, entries=_two_tools(), overrides={
        "outputs": {"after": "check", "steps": {"plot": "Plot"}, "at": "next"}})
    monkeypatch.setenv("AISCIENTIST_MCP_CONFIG", str(config))
    server, = bridge.configured_servers()
    assert server.outputs_at == "next"
    group, = bridge.standard_outputs()
    assert group.at == "next"
    assert ("a plan that runs `tables_check` runs `tables_plot` on its result right after it, each as its "
            "own step, before any step that reads that result") in bridge.outputs_note(server)
    assert bridge.load_servers(write_config(tmp_path, entries=_two_tools(), overrides={
        "outputs": {"after": "check", "steps": {"plot": "Plot"}}}))[0].outputs_at == "last"


_CURATION = ["**Curate** — Run `submit_curation` on the whole corpus.",
             "**Gene table** — `get_genes` of the curation, A genes first.",
             "**Score** — `evaluate` against the curator reference.",
             "**Report** — `retigene_write_report`."]


def test_steps_placed_next_go_between_the_result_and_the_steps_that_read_it(monkeypatch):
    """retigene-rag's verify_genes: the agent reads the A genes in their papers before get_genes gives
    the grades after its reading."""
    from aiscientist.agents.research_lab import tooling
    known = tooling._known_tool_names() | {"submit_curation", "get_genes", "evaluate", "verify_genes",
                                           "retigene_write_report"}
    monkeypatch.setattr(tooling, "_known_tool_names", lambda: known)
    group = bridge.StandardOutputs(
        after="submit_curation", steps=(("verify_genes", "Read the A genes in their papers",
                                         "Read a curation's A genes in their papers yourself. More."),),
        tools=frozenset({"submit_curation", "get_genes", "evaluate", "verify_genes"}), skill="s", at="next")
    agenda, added = complete_standard_outputs(_CURATION, [group], available={"verify_genes"})
    assert added == ["verify_genes"] and len(agenda) == 5
    assert agenda[0] == _CURATION[0] and agenda[2:] == _CURATION[1:]
    assert agenda[1] == ("**Read the A genes in their papers** — Run `verify_genes` on the result of "
                         "`submit_curation`: Read a curation's A genes in their papers yourself.")
    assert complete_standard_outputs(agenda, [group], available={"verify_genes"}) == (agenda, [])
    assert complete_standard_outputs(_CURATION, [group], available=set()) == (_CURATION, [])


_VERIFY = bridge.StandardOutputs(
    after="submit_curation", steps=(("verify_genes", "Read the A genes in their papers and record a verdict on each",
                                     "Read a curation's A genes in their papers yourself. More."),),
    tools=frozenset({"submit_curation", "get_genes", "evaluate", "verify_genes", "record_verdicts"}), skill="s",
    at="next", companions=(("verify_genes", "record_verdicts", "Keep your verdicts on a curation's genes. More."),),
    turns=12)
# The plan of the staging run 7bec1e519c10 (v0.4.29rc1), shortened: the planner made the verdicts a step of
# their own, written after the pages had left the turn.
_STAGING = ["**Curate** — Run `submit_curation` with estimate_only set to false.",
            "**Verify A genes in their papers** — Read the A genes with `verify_genes`, one page at a time.",
            "**Record verdicts on A genes** — Keep a verdict for every A gene with `record_verdicts`.",
            "**Haploinsufficient gene list** — Pull the final table with `get_genes`."]


@pytest.fixture
def retigene_names(monkeypatch):
    from aiscientist.agents.research_lab import tooling
    known = tooling._known_tool_names() | {"submit_curation", "get_genes", "evaluate", "verify_genes",
                                           "record_verdicts", "search_sentences", "retigene_write_report"}
    monkeypatch.setattr(tooling, "_known_tool_names", lambda: known)


def test_a_verdict_step_of_its_own_is_folded_into_the_verify_step(retigene_names):
    agenda, added = complete_standard_outputs(_STAGING, [_VERIFY], available={"verify_genes", "record_verdicts"})
    assert added == [] and len(agenda) == 3
    assert agenda[0] == _STAGING[0] and agenda[2] == _STAGING[3]
    assert agenda[1] == (_STAGING[1] + " In the same step, run `record_verdicts`: Keep your verdicts on a "
                         "curation's genes.")
    assert complete_standard_outputs(agenda, [_VERIFY], available={"verify_genes", "record_verdicts"}) == (
        agenda, [])


def test_an_added_verify_step_records_the_verdicts_too(retigene_names):
    agenda, added = complete_standard_outputs([_STAGING[0], _STAGING[3]], [_VERIFY],
                                              available={"verify_genes", "record_verdicts"})
    assert added == ["verify_genes"] and len(agenda) == 3
    assert agenda[1] == ("**Read the A genes in their papers and record a verdict on each** — Run `verify_genes` "
                         "on the result of `submit_curation`: Read a curation's A genes in their papers yourself. "
                         "In the same step, run `record_verdicts`: Keep your verdicts on a curation's genes.")


def test_a_verdict_step_that_also_does_other_work_is_kept(retigene_names):
    staging = list(_STAGING)
    staging[2] = "**Record and look further** — `record_verdicts`, then `search_sentences` for the B genes."
    agenda, folded = fold_companions(staging, _VERIFY)
    assert folded == ["record_verdicts"] and len(agenda) == 4 and agenda[2] == staging[2]
    assert agenda[1].endswith("In the same step, run `record_verdicts`: Keep your verdicts on a curation's genes.")
    together = [_STAGING[0], _STAGING[1] + " Then `record_verdicts`.", _STAGING[3]]
    assert fold_companions(together, _VERIFY) == (together, [])


def test_the_verify_step_gets_the_rows_turns(retigene_names):
    assert standard_step_turns(_STAGING[1], [_VERIFY]) == 12
    assert standard_step_turns(_STAGING[2], [_VERIFY]) == 12
    assert standard_step_turns(_STAGING[3], [_VERIFY]) == 0
    assert standard_step_turns(_STAGING[1], []) == 0


def _three_tools():
    return _two_tools() + [{"name": "keep", "description": "Keep a verdict on the plot. Checked.",
                            "inputSchema": copy.deepcopy(SCHEMA)}]


def test_a_row_can_run_a_tool_in_an_outputs_step_and_give_that_step_more_turns(tmp_path, monkeypatch):
    config = write_config(tmp_path, entries=_three_tools(), overrides={
        "outputs": {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["keep"]}, "turns": 12,
                    "at": "next"}})
    monkeypatch.setenv("AISCIENTIST_MCP_CONFIG", str(config))
    server, = bridge.configured_servers()
    assert (server.outputs_with, server.outputs_turns) == ((("plot", ("keep",)),), 12)
    group, = bridge.standard_outputs()
    assert group.companions == (("tables_plot", "tables_keep", "Keep a verdict on the plot. Checked."),)
    assert group.turns == 12
    assert "runs `tables_plot` (with `tables_keep` in the same step) on its result" in bridge.outputs_note(server)
    plain, = bridge.load_servers(write_config(tmp_path, entries=_three_tools(), overrides={
        "outputs": {"after": "check", "steps": {"plot": "Plot"}}}))
    assert (plain.outputs_with, plain.outputs_turns) == ((), 0)


def test_the_retigene_row_records_the_verdicts_in_the_verify_step():
    retigene, = [g for g in _groups() if g.after == "submit_curation"]
    assert [tool for tool, _, _ in retigene.steps] == ["verify_genes"]
    assert [(host, tool) for host, tool, _ in retigene.companions] == [("verify_genes", "record_verdicts")]
    assert retigene.turns == 18 and retigene.at == "next"


@pytest.mark.parametrize("outputs", [
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"keep": ["plot"]}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["other"]}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["check"]}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["plot"]}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": []}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["keep", "keep"]}},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": "keep"}},
    {"after": "check", "steps": {"plot": "Plot"}, "turns": 12},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["keep"]}, "turns": 25},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["keep"]}, "turns": "12"},
    {"after": "check", "steps": {"plot": "Plot"}, "with": {"plot": ["keep"]}, "turns": True},
])
def test_invalid_companions_and_turns_are_refused(tmp_path, outputs):
    config = write_config(tmp_path, entries=_three_tools(), overrides={"outputs": outputs})
    with pytest.raises(ValueError):
        bridge.load_servers(config)


@pytest.mark.parametrize("outputs", [
    [], "check", {"after": "check"}, {"after": "check", "steps": {"plot": "x"}, "extra": 1},
    {"after": "check", "steps": {"plot": "Plot"}, "at": "first"},
    {"after": "other", "steps": {"plot": "Plot"}}, {"after": "check", "steps": {}},
    {"after": "check", "steps": {"other": "Plot"}}, {"after": "check", "steps": {"check": "Again"}},
    {"after": "check", "steps": {"plot": ""}}, {"after": "check", "steps": {"plot": "x" * 81}},
    {"after": "check", "steps": {"plot": 1}},
])
def test_invalid_outputs_are_refused(tmp_path, outputs):
    config = write_config(tmp_path, entries=_two_tools(), overrides={"outputs": outputs})
    with pytest.raises(ValueError):
        bridge.load_servers(config)


def test_the_report_tool_is_not_a_standard_output(tmp_path):
    config = write_config(tmp_path, entries=_two_tools(), overrides={
        "report": "plot", "outputs": {"after": "check", "steps": {"plot": "Plot"}}})
    with pytest.raises(ValueError):
        bridge.load_servers(config)


# --- the pass ------------------------------------------------------------------------------------

def test_jins_plan_gets_the_violin_and_feature_plots_after_its_dot_plot():
    agenda, added = complete_standard_outputs(_JIN, _groups(), available=_ATLAS)
    assert added == ["plot_violin", "plot_featureplot"]
    assert agenda[:5] == _JIN
    assert agenda[5].startswith("**Violin plot of per-cell expression** — Run `plot_violin` on the "
                                "result of `submit_query`: scanpy violin plot")
    assert agenda[6].startswith("**UMAP feature plot** — Run `plot_featureplot` on the result of "
                                "`submit_query`")
    assert agenda[6].endswith(".") and len(agenda) == 7


def test_the_added_steps_go_before_the_report():
    agenda, _ = complete_standard_outputs([*_JIN[:2], _REPORT], _groups(), available=_ATLAS)
    assert agenda[0:2] == _JIN[:2] and agenda[-1] == _REPORT
    assert [s.split("`")[1] for s in agenda[2:-1]] == [
        "get_summary", "plot_dotplot", "plot_violin", "plot_featureplot"]


def test_a_plan_that_plots_an_earlier_query_is_left_as_it_is():
    """A later message ("show the violin plot of that query") reads an earlier result."""
    follow_up = ["**Violin plot** — Run `plot_violin` on query HRCA__LRAT."]
    assert complete_standard_outputs(follow_up, _groups(), available=_ATLAS) == (follow_up, [])


def test_a_complete_plan_and_the_users_limit_are_kept():
    full, _ = complete_standard_outputs(_JIN, _groups(), available=_ATLAS)
    assert complete_standard_outputs(full, _groups(), available=_ATLAS) == (full, [])
    _, added = complete_standard_outputs(_JIN, _groups(), available=_ATLAS,
                                         allows=lambda tool: tool != "plot_violin")
    assert added == ["plot_featureplot"]
    _, added = complete_standard_outputs(_JIN, _groups(), available=set(_ATLAS) - {"plot_violin"})
    assert added == ["plot_featureplot"]


def test_what_is_now_planned_leaves_the_later_list():
    later = ["Show UMAP feature plots of these markers across the atlas.",
             "Show per-cell violin plots of these markers within each cell type.",
             "Write a short Markdown report of the marker check.",
             "Compare the markers between the F and M arms."]
    assert later_without(later, ["plot_violin", "plot_featureplot"]) == later[2:]
    assert later_without(later, []) == later


# --- in the planner --------------------------------------------------------------------------------

def _tool(name):
    return HarnessTool(name, f"{name} tool", {"type": "object", "properties": {}},
                       lambda _a, _c: {"status": "ok"}, category="analysis")


@pytest.fixture
def atlas_attached(monkeypatch):
    """An approved atlas, attached to the chat: the Atlas steps can run (agents/plan_inputs.py)."""
    monkeypatch.setenv("AISCIENTIST_ATLAS_FILES", "hrca/v1=/atlases/hrca.h5ad")
    return {"dataset_path": "/atlases/hrca.h5ad"}


def _lab(reply: dict, decisions: dict, **config):
    def complete(messages):
        if "Principal Investigator of a bioinformatics lab" in messages[0]["content"]:
            return json.dumps(reply)
        return "{}"
    return ResearchLab(HarnessContext(decisions=decisions, tunnel_port=1, model="m"), LabConfig(**config),
                       complete_fn=complete,
                       scientist=ResearchHarness(catalog=[_tool(n) for n in _ATLAS]))


_LATER = ["Show UMAP feature plots of these markers across the atlas.",
          "Compare the markers between the F and M arms."]


def test_the_planner_is_told_and_the_draft_is_completed(atlas_attached):
    assert "A SERVER'S STANDARD OUTPUTS COME WITH ITS RESULT" in _PI_SYSTEM
    assert "standard output of a tool the plan runs" in _PLAN_REVIEW_CRITIC_SYSTEM
    events: list[dict] = []
    lab = _lab({"breadth": "specific", "agenda": _JIN, "later": _LATER}, atlas_attached)
    kind, agenda = lab._pi_plan("Check marker gene expression in this dataset?", events.append)
    assert kind == "agenda" and agenda[:5] == _JIN
    assert [s.split("`")[1] for s in agenda[5:]] == ["plot_violin", "plot_featureplot"]
    assert {"type": "plan_standard_outputs", "added": ["plot_violin", "plot_featureplot"]} in events
    assert lab.later == _LATER[1:]
    assert {"type": "plan_later", "later": _LATER[1:], "breadth": "specific"} in events


def test_a_later_message_of_the_chat_gets_none(atlas_attached):
    lab = _lab({"agenda": _JIN, "later": _LATER}, atlas_attached,
               prior_work="EARLIER IN THIS CONVERSATION — LRAT.")
    _, agenda = lab._pi_plan("now show RHO", lambda _e: None)
    assert agenda == _JIN and lab.later == _LATER


def test_the_progress_line_says_what_was_added():
    from aiscientist.gateway import app as gw_app
    said, = gw_app._lab_event_to_chat({"type": "plan_standard_outputs",
                                       "added": ["plot_violin", "plot_featureplot"]})
    text = json.dumps(said)
    assert "Also planned: `plot_violin`, `plot_featureplot`" in text
    assert gw_app._lab_event_to_chat({"type": "plan_standard_outputs", "added": []}) == []


# --- a registered tool named by its server's own name ----------------------------------------------

def _mcp(names):
    return [SimpleNamespace(name=n, parameters={"type": "object", "properties": {}}) for n in names]


def test_a_server_name_is_written_as_the_registered_tool():
    catalog = _mcp(["mcp_run_clustering", "mcp_run_marker_annotation", "mcp_run_de", "deep_literature"])
    team_plan = ["**Clustering** — Cluster the cells with `run_clustering` at a stable resolution.",
                 "**Annotation** — Label the clusters with run_marker_annotation(reference=\"retina\").",
                 "**Contrast** — Rank genes with run_de in contrast mode.",
                 "**Literature** — Search with `deep_literature`."]
    fixed, findings = check_plan_tooling(retick_tools(team_plan, retick_names(catalog)), catalog)
    assert "`mcp_run_clustering`" in fixed[0]
    assert "mcp_run_marker_annotation" in fixed[1] and "`mcp_run_de`" in fixed[2]
    assert "`deep_literature`" in fixed[3] and "mcp_deep_literature" not in fixed[3]
    assert findings == []                         # the same tool: nothing to warn the reviewer about
    assert "deep_literature" not in retick_names(catalog)[4:]


def test_a_name_two_tools_answer_to_is_not_guessed(monkeypatch):
    from aiscientist.agents.research_lab import tooling
    catalog = _mcp(["mcp_run_de", "other_run_de"])
    monkeypatch.setattr(tooling, "canonical_tool_name",
                        lambda name: "run_de" if name.endswith("run_de") else name)
    fixed, findings = check_plan_tooling(["**DE** — `run_de` in contrast mode."], catalog)
    assert fixed == ["**DE** — `run_de` in contrast mode."]
    assert findings == [{"kind": "unknown_tool", "tool": "run_de", "detail": ""}]


def test_the_scientist_gets_the_rows_turns_on_the_verify_step(retigene_names, monkeypatch):
    monkeypatch.setattr(bridge, "standard_outputs", lambda: (_VERIFY,))
    lab = SimpleNamespace(scientist=SimpleNamespace(config=SimpleNamespace(max_steps=8)))
    assert ResearchLab._registry_step_turns(lab, _STAGING[1]) == 4
    assert ResearchLab._registry_step_turns(lab, _STAGING[3]) == 0
    monkeypatch.setattr(bridge, "standard_outputs", lambda: (_ for _ in ()).throw(ValueError("bad registry")))
    assert ResearchLab._registry_step_turns(lab, _STAGING[1]) == 0


# --- scGPT: the annotation brings its comparison (RCHENLAB/AiScientist#179, production run P7) ----------

_SCGPT = ["mcp_scgpt_annotate", "mcp_scgpt_compare", "mcp_scgpt_job_status"]
_P7 = ["**Annotate cell types with scGPT** — Run `mcp_scgpt_annotate` on the attached query and collect "
       "the predicted labels, confidence and UMAP figures.",
       "**Track the annotation** — Poll `mcp_scgpt_job_status` until the annotation completes."]


def test_the_scgpt_row_adds_the_comparison_to_an_annotation_and_keeps_it_off_the_gpu():
    scgpt, = [g for g in _groups() if g.skill == "annotate-cells-with-scgpt-mcp"]
    assert scgpt.after == "mcp_scgpt_annotate"
    assert [tool for tool, _, _ in scgpt.steps] == ["mcp_scgpt_compare"]
    server, = [s for s in bridge.configured_servers() if s.name == "scgpt-annotation"]
    assert "a plan that runs `mcp_scgpt_annotate` also runs `mcp_scgpt_compare`" in bridge.outputs_note(server)
    assert {name: server.needs_gpu(name) for name in ("scgpt_annotate", "scgpt_compare", "scgpt_job_status")} \
        == {"scgpt_annotate": True, "scgpt_compare": False, "scgpt_job_status": False}
    # The UMAP comes with the annotation itself: its description says so, and it is sent whole.
    annotate = next(tool for tool in server.tools if tool["name"] == "scgpt_annotate")
    assert "The result names two figures: the UMAP of the predicted labels and of the per-cell confidence" \
        in annotate["description"]


def test_a_plan_for_the_skills_question_gets_both_outputs():
    agenda, added = complete_standard_outputs([*_P7, "**Report** — Write the report of the annotation."],
                                              _groups(), available=_SCGPT)
    assert added == ["mcp_scgpt_compare"]
    assert agenda[:2] == _P7 and agenda[-1].startswith("**Report**")
    assert agenda[2].startswith("**Compare the labels with the query's clusters and marker genes** — Run "
                                "`mcp_scgpt_compare` on the result of `mcp_scgpt_annotate`")
    assert complete_standard_outputs(agenda, _groups(), available=_SCGPT) == (agenda, [])


def test_the_planner_adds_the_comparison_to_an_scgpt_annotation():
    events: list[dict] = []

    def complete(messages):
        if "Principal Investigator of a bioinformatics lab" in messages[0]["content"]:
            return json.dumps({"breadth": "specific", "agenda": _P7, "later": []})
        return "{}"
    lab = ResearchLab(HarnessContext(decisions={"dataset_path": "/data/heca-scgpt-query.h5ad"}, tunnel_port=1,
                                     model="m"), LabConfig(), complete_fn=complete,
                      scientist=ResearchHarness(catalog=[_tool(n) for n in _SCGPT]))
    kind, agenda = lab._pi_plan("Annotate the cell types of this retina query with scGPT.", events.append)
    assert kind == "agenda" and agenda[:2] == _P7
    assert [s.split("`")[1] for s in agenda[2:]] == ["mcp_scgpt_compare"]
    assert {"type": "plan_standard_outputs", "added": ["mcp_scgpt_compare"]} in events
