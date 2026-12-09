"""What one Scientist turn and the planner's list spend on tool definitions (RCHENLAB/AiScientist issue 155).

An MCP tool's documentation page used to ride in its description, and each server's note in every one
of its tools: about 150,000 characters on every Scientist turn. The model is now sent the short part;
the page stays on the tool for ``read_tool_source``, and each server note is stated once per request.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from aiscientist.agents.mcp_bridge import configured_servers
from aiscientist.agents.mcp_descriptions import CARRIED, normalized, sent_description, split_documentation
from aiscientist.agents.research_harness import HarnessContext, ResearchHarness, server_notes
from aiscientist.agents.research_lab.tooling import _planner_tools_block

ROOT = Path(__file__).resolve().parents[1]
TURN_BUDGET = 101_000        # characters of tool definitions sent with one Scientist turn
PLANNER_BUDGET = 45_000      # characters of the planner's tool list (102,156 before #155)
# Raised from 95,000 and 40,000 for retigene-rag 0.0.8's verify_genes and record_verdicts (about 1,800
# characters of definitions), to 99,000 and 44,000 for scgpt-annotation 0.0.4's scgpt_compare, then to 101,000
# and 45,000 for retigene-rag 0.0.11's three gene-mechanism tools (about 2,600 characters, each description cut to
# its short part): the planner's list is 44,116, a turn with model-written code on 100,572.
ENTRIES = [(server.name, entry) for server in configured_servers() for entry in server.tools]


def _script():
    spec = importlib.util.spec_from_file_location("tool_definition_sizes", ROOT / "scripts" / "tool_definition_sizes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sizes():
    return _script()


@pytest.fixture
def catalog(sizes):
    with sizes.offline_catalog() as tools:
        yield tools


@pytest.fixture
def catalog_with_code(sizes, model_written_code):
    """The catalog on a deployment that turned model-written code on (``run_code``, ``run_shell``,
    ``run_in_environment`` and the tools that serve them are offered too)."""
    with sizes.offline_catalog() as tools:
        yield tools


def _mcp(catalog):
    return [t for t in catalog if t.provider.get("provider") == "mcp"]


def _finishing_chat(seen):
    def chat(messages, tools):
        seen.append((messages, tools))
        return {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
            "name": "finish", "arguments": json.dumps({"answer": "done"})}}]}
    return chat


def test_tool_definitions_fit_the_budget(sizes, catalog):
    report = sizes.measure(catalog)
    table = sizes.render(report)
    # The planner is shown every MCP tool but the servers' ``*_job_status`` polls (the platform polls).
    polls = [entry for _server, entry in ENTRIES if entry["name"].endswith("_job_status")]
    assert report["turn"]["mcp_tools"] == len(ENTRIES), table
    assert report["planner"]["mcp_tools"] == len(ENTRIES) - len(polls) and len(polls) == 7, table
    assert report["turn"]["chars"] <= TURN_BUDGET, table
    assert report["planner"]["chars"] <= PLANNER_BUDGET, table
    assert report["turn"]["mcp_parts"]["page"] == report["turn"]["mcp_parts"]["note"] == 0, table
    assert report["planner"]["mcp_parts"]["page"] == report["planner"]["mcp_parts"]["note"] == 0, table
    assert report["turn"]["system_notes_chars"] > 0 and report["planner"]["notes_chars"] > 0, table


def test_a_turn_fits_the_budget_with_model_written_code_on(sizes, catalog_with_code):
    # The planner's list is over its budget in this configuration (the code tools' descriptions and
    # every tool's settings); the deployment keeps the switch off (RCHENLAB/AiScientist#150).
    report = sizes.measure(catalog_with_code)
    assert {"run_code", "run_in_environment"} <= {t.name for t in catalog_with_code}
    assert report["turn"]["chars"] <= TURN_BUDGET, sizes.render(report)


def test_the_script_prints_each_part_per_server_for_a_turn_and_the_planner_list(sizes, catalog, capsys):
    report = sizes.measure(catalog)
    servers = {server.name for server in configured_servers()}
    assert set(report["turn"]["servers"]) == set(report["planner"]["servers"]) == servers
    for section, parts in (("turn", sizes.PARTS), ("planner", sizes.PLANNER_PARTS)):
        rows = report[section]["servers"].values()
        assert sum(row["chars"] for row in rows) == report[section]["mcp_chars"]
        for row in rows:
            assert sum(row[p] for p in parts) == row["chars"]
    assert sizes.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["turn"]["chars"] == report["turn"]["chars"]


def test_budget_counts_the_skills_run_in_environment_lists_on_the_deployment(sizes, catalog):
    listed = sizes.measure(catalog)["environment_skills"]
    assert {server.skill for server in configured_servers()} <= set(listed)
    assert set(sizes.RELEASE_ENVIRONMENTS) <= set(listed)


def test_run_in_environment_lists_each_skill_without_its_image_digest(catalog_with_code):
    tool = next(t for t in catalog_with_code if t.name == "run_in_environment")
    listing = tool.description[tool.description.index("Skills that declare an environment:"):]
    for server in configured_servers():
        assert f"  - {server.skill}: {server.image.split('@sha256:')[0]}\n" in listing + "\n"
    assert "@sha256:" not in json.dumps(tool.schema())


@pytest.mark.parametrize("server,entry", ENTRIES, ids=[f"{s}:{e['name']}" for s, e in ENTRIES])
def test_split_round_trips_every_snapshot_entry(server, entry):
    text = entry["description"]
    short, page = split_documentation(entry["name"], text)
    assert short.strip()
    if page:
        assert page.startswith(f"# {entry['name']}\n")
        assert short + "\n\n" + page == text
    else:
        assert short == text
    assert sent_description(server, entry).startswith(short.strip())


def test_the_servers_that_append_pages_are_split():
    paged = {server for server, entry in ENTRIES if split_documentation(entry["name"], entry["description"])[1]}
    assert {"scrna-analysis", "literature"} <= paged


def test_no_documentation_page_or_server_note_is_sent_in_a_description(catalog):
    notes = {t.server_note for t in _mcp(catalog)}
    assert "" not in notes
    for tool in catalog:
        assert "<!-- generated:parameters -->" not in tool.description, tool.name
    for tool in _mcp(catalog):
        assert not re.search(r"(?m)^#{1,6} ", tool.description), tool.name
        assert not any(note in tool.description for note in notes), tool.name


def test_each_server_note_is_stated_once_per_scientist_request(catalog):
    seen = []
    ResearchHarness(catalog=catalog, chat_fn=_finishing_chat(seen)).run("Say done.", HarnessContext(decisions={}))
    messages, tools = seen[0]
    sent = messages[0]["content"] + json.dumps(tools)
    notes = {t.server_note for t in _mcp(catalog)}
    # Seven analysis servers share one note; scgpt-annotation adds its standard outputs to it.
    assert len(notes) == 4
    for note in notes:
        assert all(sent.count(part) == 1 for part in _stated(note, catalog)), note[:60]
    assert "read_tool_source(tool=...)" in messages[0]["content"]
    # Every server is named on its note's lines, so no MCP tool is left without its note.
    lines = [row for row in messages[0]["content"].splitlines() if row.startswith("- ")]
    for tool in _mcp(catalog):
        for part in _stated(tool.server_note, catalog):
            line = next(row for row in lines if row.endswith(": " + part))
            assert tool.provider["server"] in line[2:].split(": ", 1)[0].split(", "), tool.name


def _stated(note, catalog):
    """How a server's note is written: whole, or the shared analysis note and the sentence added to it."""
    shared = next(t.server_note for t in _mcp(catalog) if t.provider["server"] == "scrna-analysis")
    return [shared, note[len(shared):].strip()] if note != shared and note.startswith(shared) else [note]


def test_each_server_note_is_stated_once_in_the_planner_list(catalog):
    block = _planner_tools_block(catalog, {})
    for note in {t.server_note for t in _mcp(catalog)}:
        assert all(block.count(part) == 1 for part in _stated(note, catalog)), note[:60]
    assert "read_tool_source(tool=...)" not in block


def test_the_planner_list_carries_no_documentation_page(catalog):
    block = _planner_tools_block(catalog, {})
    assert "<!-- generated:parameters -->" not in block
    assert not re.search(r"(?m)^#{1,6} ", block)
    for server, entry in ENTRIES:
        _short, page = split_documentation(entry["name"], entry["description"])
        if page:   # the page's first paragraph after its heading is not the short part's text
            first = normalized(page.split("\n\n")[1])
            assert first not in normalized(block), f"{server}:{entry['name']}"
    line = next(row for row in block.splitlines() if row.startswith("- mcp_run_de: "))
    assert "Settings: " in line and "reference (" in line and "stratify_by (" in line


def test_an_exact_args_step_sends_the_same_tools_and_only_its_servers_notes(catalog):
    seen = []
    ResearchHarness(catalog=catalog, chat_fn=_finishing_chat(seen)).run(
        "Run the approved DE.", HarnessContext(decisions={}),
        pinned_args={"mcp_run_de": {}}, exact_args=True, planned_tools=["mcp_run_de"])
    messages, tools = seen[0]
    names = {t["function"]["name"] for t in tools}
    mcp = {t.name for t in _mcp(catalog)}
    assert "mcp_run_de" in names and "read_tool_source" in names
    assert names & mcp == {"mcp_run_de"} | {n for n in mcp if n.endswith("_job_status")}
    by_server = {t.provider["server"]: t.server_note for t in _mcp(catalog)}
    assert messages[0]["content"].count(by_server["scrna-analysis"]) == 1
    assert by_server["retigene-rag"] not in messages[0]["content"]
    assert by_server["atlas-expression-exploration"] not in messages[0]["content"]


def test_a_note_that_adds_to_a_shared_note_states_only_its_addition():
    from types import SimpleNamespace
    tools = [SimpleNamespace(name=name, server_note=note, provider={"server": server}) for name, server, note in (
        ("a", "one", "Shared note."), ("b", "two", "Shared note."), ("c", "three", "Shared note. Three's outputs."))]
    assert server_notes(tools).splitlines()[1:] == ["- one, two, three: Shared note.", "- three: Three's outputs."]
    # Alone, the server's note is written whole.
    assert server_notes(tools[2:]).splitlines()[1:] == ["- three: Shared note. Three's outputs."]


def test_no_server_note_no_block():
    from aiscientist.agents.research_harness import default_catalog
    assert server_notes(default_catalog(), reader=True) == ""


def test_read_tool_source_returns_each_mcp_tools_full_documentation(catalog):
    reader = next(t for t in catalog if t.name == "read_tool_source")
    by_name = {server.planner_name(entry["name"]): entry for server in configured_servers() for entry in server.tools}
    for tool in _mcp(catalog):
        out = reader.executor({"tool": tool.name}, None)
        assert out["documentation"] == by_name[tool.name]["description"], tool.name
        assert out["declared_description"] == tool.description
        assert out["server_note"] == tool.server_note
        assert "source" not in out
        assert "run_code" not in out["note"]       # withheld while model-written code is off
    refused = reader.executor({"tool": "mcp_run_de", "symbol": "_write_table"}, None)
    assert "MCP tool" in refused["error"]


def test_read_tool_source_points_at_run_code_only_where_it_is_offered(catalog_with_code):
    reader = next(t for t in catalog_with_code if t.name == "read_tool_source")
    assert "run_code" in reader.executor({"tool": "mcp_run_de"}, None)["note"]


@pytest.mark.parametrize("key", sorted(CARRIED), ids=[f"{s}:{t}" for s, t in sorted(CARRIED)])
def test_carried_sentences_are_in_the_page_and_not_yet_in_the_short_part(key):
    server, name = key
    entry = next(e for s, e in ENTRIES if s == server and e["name"] == name)
    short, page = split_documentation(name, entry["description"])
    for sentence in CARRIED[key]:
        assert normalized(sentence) in normalized(page), "no longer in the page: review this entry"
        assert normalized(sentence) not in normalized(short), "the server's short part says it now: remove the entry"
        assert normalized(sentence) in sent_description(server, entry)


def test_the_planner_is_not_shown_polls_or_plumbing(catalog):
    """A plan step is an analysis: the platform waits for a task and polls it, and it chooses the
    analysis folder and whether to recompute. The Scientist keeps every one of those tools and
    arguments; the planner's list leaves them out (issue 155)."""
    text = _planner_tools_block(catalog, {})
    names = {t.name for t in catalog}
    assert "mcp_scrna_job_status" in names and "- mcp_scrna_job_status:" not in text
    assert "- mcp_cellqc_job_status:" not in text and "- mcp_literature_job_status:" not in text
    assert "- query_status:" in text and "- curation_status:" in text      # a step can wait on these
    line = next(row for row in text.splitlines() if row.startswith("- mcp_run_de:"))
    assert "groupby (string)" in line and "stratify_by (string)" in line
    assert "analysis_id" not in line and "rerun" not in line
    # The Atlas server's list_queries is offered under a name that says whose queries it lists.
    assert "- atlas_list_queries:" in text and "- list_queries:" not in text
