#!/usr/bin/env python3
"""How many characters the tool definitions take on one Scientist turn and in the planner's list.

Every Scientist turn sends the definition of every tool in its catalog (``json.dumps(tool.schema())``
for each, see ``ResearchHarness.run``); the planner's prompt lists every tool with its description
(``research_lab.tooling._planner_tool_description``). This script builds that catalog offline, as the
gateway builds it for a run, and prints where the characters go (RCHENLAB/AiScientist issue 155):

    PYTHONPATH=$PWD/src python scripts/tool_definition_sizes.py           # table
    PYTHONPATH=$PWD/src python scripts/tool_definition_sizes.py --json    # the same numbers as JSON

Each MCP tool's sent description is broken down against its reviewed snapshot entry
(``agents/mcp_catalog/mcp/*.tools.json``):

    short     the tool's own description, up to its documentation heading (``# <tool name>``)
    page      the documentation page the server appends after that heading
    note      the server note the platform adds (the adapter's ``description``)
    carried   sentences the platform copies from the page into the short part
    schema    the parameter schema
    envelope  the rest: the tool's name, the ``MCP <server>:`` prefix and the JSON keys

A tool's line in the planner's list has the same description parts, then:

    settings  the ``Settings: ...`` list of the parameters it takes (``_planner_tool_settings``)
    rest      ``- <name>: ``, the ``MCP <server>:`` prefix, the declared defaults and the newline

Per-turn numbers are characters of the JSON sent; the planner's are characters of its prompt text.
Tokens are about a quarter of either. Nothing runs and nothing is sent anywhere: the executors, the
HPC3 shell and the skill bindings are stand-ins (see ``offline_catalog``), so only the definitions are
real. ``run_in_environment`` lists the skills that declare their own environment; where the pinned
skills release is not installed, those of release v0.2.11 stand in for it (``RELEASE_ENVIRONMENTS``
and each MCP server's skill at its pinned image), so the totals are the deployment's.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from types import SimpleNamespace
from typing import Any, Iterator
from unittest import mock

PARTS = ("short", "page", "note", "carried", "schema", "envelope")
PLANNER_PARTS = ("short", "page", "note", "carried", "settings", "rest")

# The skills of release v0.2.11 (configs/skills_registry.json) that declare their own environment
# and that no MCP server pins: with each MCP server's skill at its image, they are what
# run_in_environment lists on the deployment.
RELEASE_ENVIRONMENTS = {"qc-snrna-with-cellqc-standalone": "bioconda:cellqc=0.3.6 r-doubletfinder python=3.12"}


def _heading(name: str, text: str) -> int:
    """Where the tool's documentation page starts in ``text`` (``\\n\\n# <name>`` on its own line), or -1."""
    marker = "\n\n# " + name
    start = text.find(marker)
    while start != -1:
        end = start + len(marker)
        if end == len(text) or text[end] == "\n":
            return start
        start = text.find(marker, start + 1)
    return -1


class _Executor:
    """Stands in for the HPC3 executor: it can run images, so the MCP tools are offered."""

    supports_skill_policy = True

    def run_in_image(self, *_args: Any, **_kwargs: Any) -> dict:
        raise RuntimeError("offline catalog: nothing runs")

    def run(self, *_args: Any, **_kwargs: Any) -> dict:
        raise RuntimeError("offline catalog: nothing runs")


@contextlib.contextmanager
def offline_catalog() -> Iterator[list]:
    """The tools a Scientist step is offered on the deployment, built without HPC3 or a skills release.

    ``build_scientist_catalog`` with an executor that can run images and an HPC3 shell with lab
    environments on (as the deployment has them), plus the three tools ``ResearchLab`` attaches to every
    Scientist (``search_skills``, ``read_skill_reference``, ``read_tool_source``). The MCP tools come from
    the real ``build_mcp_tools``; only its three deployment checks answer yes here: each server's skill
    is bound to the server's pinned image, an Atlas is attached, and the RetiGene index is set up.
    Without an installed skills release, the release's skills that declare an environment are added
    (``RELEASE_ENVIRONMENTS`` and the MCP servers' skills), as ``run_in_environment`` lists them.
    Everything patched is restored on exit."""
    from aiscientist.agents import atlas_expression, retigene, skills
    from aiscientist.agents.mcp_bridge import configured_servers
    from aiscientist.agents.registry import build_scientist_catalog
    from aiscientist.agents.tool_source import make_tool_source_tool

    bound = {server.skill: server for server in configured_servers()}
    real_get_skill = skills.get_skill

    def get_skill(name: str):
        server = bound.get(name)
        if server is None:
            return real_get_skill(name)
        return SimpleNamespace(name=name, version="offline", image=server.image, category=None)

    skills.refresh_skills()
    release: dict[str, Any] = {}
    if not any(s.image for s in skills.SKILLS.values()):
        wanted = {**{server.skill: server.image for server in bound.values()}, **RELEASE_ENVIRONMENTS}
        release = {name: skills.Skill(name=name, image=image) for name, image in wanted.items()}
    shell = SimpleNamespace(environments=object(), resolve_environments=lambda _ids: [], workspace=None)
    with mock.patch.dict(skills.SKILLS, release), \
            mock.patch.object(skills, "refresh_skills", lambda: False), \
            mock.patch.object(skills, "get_skill", get_skill), \
            mock.patch.object(atlas_expression, "atlases_available", lambda: True), \
            mock.patch.object(retigene, "index_available", lambda: True):
        catalog = build_scientist_catalog(code_executor=_Executor(), hpc_shell=shell)
        catalog += [skills.make_search_skills_tool(), skills.make_skill_reference_tool(),
                    make_tool_source_tool(lambda: list(catalog))]
        yield catalog


def _snapshot_entries() -> dict[str, tuple[Any, dict]]:
    """``{planner name: (server, snapshot entry)}`` for every configured MCP tool."""
    from aiscientist.agents.mcp_bridge import configured_servers
    return {server.planner_name(entry["name"]): (server, entry)
            for server in configured_servers() for entry in server.tools}


def _json_len(text: str) -> int:
    return len(json.dumps(text)) - 2


def _description_parts(tool: Any, server: Any, entry: dict, measure=len) -> dict[str, int]:
    """The parts of an MCP tool's sent description, measured with ``measure``.

    The sent text is ``MCP <server>: `` + the snapshot text, or only its short part, + whatever the
    platform appends: the server note (``tool.server_note``, or, where the tool has no such field, all
    of the appended text) and the carried sentences."""
    sent = tool.description
    prefix = f"MCP {server.name}: "
    body = sent[len(prefix):] if sent.startswith(prefix) else sent
    text = entry["description"]
    cut = _heading(entry["name"], text)
    short, page = (text[:cut], text[cut:]) if cut >= 0 else (text, "")
    parts = dict.fromkeys(("short", "page", "note", "carried"), 0)
    if body.startswith(text):
        parts["short"], parts["page"], rest = measure(short), measure(page), body[len(text):]
    elif body.startswith(short.strip()):
        parts["short"], rest = measure(short.strip()), body[len(short.strip()):]
    else:                                            # not built from this snapshot entry: count it whole
        parts["short"], rest = measure(body), ""
    note = getattr(tool, "server_note", None)
    if note is None:                                 # the note was appended to every description
        parts["note"] = measure(rest)
    else:
        noted = bool(note) and rest.endswith(note)
        parts["note"] = measure(note) if noted else 0
        parts["carried"] = measure(rest[:len(rest) - len(note)] if noted else rest)
    parts["envelope_text"] = measure(sent) - sum(parts.values())
    return parts


def _server_notes(tools: list, *, reader: bool) -> str:
    try:
        from aiscientist.agents.research_harness import server_notes
    except ImportError:                              # notes were part of each description
        return ""
    return server_notes(tools, reader=reader)


def _planner_settings() -> Any:
    """``_planner_tool_settings`` (the ``Settings: ...`` the planner's list gives each tool), wherever
    this checkout defines it, or a stand-in that adds nothing."""
    from aiscientist.agents import research_lab
    from aiscientist.agents.research_lab import tooling
    return (getattr(tooling, "_planner_tool_settings", None)
            or getattr(research_lab, "_planner_tool_settings", None) or (lambda _tool: ""))


def _planner_line(tool: Any) -> str:
    """The tool's line in the planner's list (with no input missing), newline included."""
    from aiscientist.agents.research_lab import tooling
    return f"- {tool.name}: {tooling._planner_tool_description(tool)}" + _planner_settings()(tool) + "\n"


def _planner_text(catalog: list) -> str:
    """The planner's tool list, as ``ResearchLab._pi_plan`` writes it (with no input missing)."""
    from aiscientist.agents.research_lab import tooling
    block = getattr(tooling, "_planner_tools_block", None)
    if block is not None:
        return block(catalog, {})
    from aiscientist.agents.research_lab.step_kinds import _REPORT_TOOL_LINE
    return "".join(_planner_line(t) for t in catalog if t.name != "finish") + _REPORT_TOOL_LINE


def _environment_skills() -> list[str]:
    """The skills ``run_in_environment`` lists: those that declare their own environment."""
    from aiscientist.agents.skills import SKILLS
    return sorted(s.name for s in SKILLS.values() if s.image)


def measure(catalog: list) -> dict[str, Any]:
    """Characters per part, per server and in total, for one Scientist turn and the planner list."""
    entries = _snapshot_entries()
    settings = _planner_settings()
    turn: dict[str, Any] = {"tools": len(catalog), "chars": 0, "local_tools": 0, "local_chars": 0,
                            "mcp_tools": 0, "mcp_chars": 0, "mcp_parts": dict.fromkeys(PARTS, 0),
                            "servers": {}}
    planner: dict[str, Any] = {"chars": 0, "local_tools": 0, "local_chars": 0, "mcp_tools": 0,
                               "mcp_chars": 0, "mcp_parts": dict.fromkeys(PLANNER_PARTS, 0), "servers": {}}
    text = _planner_text(catalog)
    for tool in catalog:
        chars = len(json.dumps(tool.schema()))
        turn["chars"] += chars
        # A tool the planner is not shown (``finish``, a server's ``*_job_status``) has no line.
        line = _planner_line(tool) if f"\n- {tool.name}: " in "\n" + text else ""
        if tool.name not in entries:
            turn["local_tools"] += 1
            turn["local_chars"] += chars
            planner["local_tools"] += bool(line)
            planner["local_chars"] += len(line)
            continue
        server, entry = entries[tool.name]
        parts = _description_parts(tool, server, entry, _json_len)
        parts["schema"] = len(json.dumps(tool.parameters))
        parts["envelope"] = chars - sum(parts[p] for p in PARTS if p != "envelope")
        del parts["envelope_text"]
        row = turn["servers"].setdefault(server.name, {"tools": 0, "chars": 0, **dict.fromkeys(PARTS, 0)})
        row["tools"] += 1
        row["chars"] += chars
        turn["mcp_tools"] += 1
        turn["mcp_chars"] += chars
        for part in PARTS:
            row[part] += parts[part]
            turn["mcp_parts"][part] += parts[part]
        if not line:
            continue
        # The tool's planner line: its description (the parts above, as plain text), the settings it
        # takes, and the rest (``- <name>: ``, ``MCP <server>: ``, the declared defaults, the newline).
        described = _description_parts(tool, server, entry)
        line_parts = {p: described[p] for p in ("short", "page", "note", "carried")}
        line_parts["settings"] = len(settings(tool))
        line_parts["rest"] = len(line) - sum(line_parts.values())
        prow = planner["servers"].setdefault(server.name, {"tools": 0, "chars": 0,
                                                           **dict.fromkeys(PLANNER_PARTS, 0)})
        prow["tools"] += 1
        prow["chars"] += len(line)
        planner["mcp_tools"] += 1
        planner["mcp_chars"] += len(line)
        for part in PLANNER_PARTS:
            prow[part] += line_parts[part]
            planner["mcp_parts"][part] += line_parts[part]
    reader = any(t.name == "read_tool_source" for t in catalog)
    turn["system_notes_chars"] = len(_server_notes(catalog, reader=reader))
    planner_notes = _server_notes([t for t in catalog if t.name != "finish"], reader=False)
    planner["chars"] = len(text)
    planner["notes_chars"] = len(planner_notes) if planner_notes and planner_notes in text else 0
    return {"environment_skills": _environment_skills(), "turn": turn, "planner": planner}


def _server_table(section: dict[str, Any], parts: tuple[str, ...]) -> list[str]:
    """One row per MCP server (largest first) and their total, with ``parts`` as columns."""
    lines = [f"  {'MCP server':<30}{'tools':>6}{'chars':>9}" + "".join(f"{p:>9}" for p in parts)]
    for name, row in sorted(section["servers"].items(), key=lambda kv: -kv[1]["chars"]):
        lines.append(f"  {name:<30}{row['tools']:>6}{row['chars']:>9,}" + "".join(f"{row[p]:>9,}" for p in parts))
    lines.append(f"  {'all MCP servers':<30}{section['mcp_tools']:>6}{section['mcp_chars']:>9,}"
                 + "".join(f"{section['mcp_parts'][p]:>9,}" for p in parts))
    return lines


def render(report: dict[str, Any]) -> str:
    turn, planner = report["turn"], report["planner"]
    return "\n".join([
        f"One Scientist turn: {turn['tools']} tools, {turn['chars']:,} chars (~{turn['chars'] // 4:,} tokens)",
        f"  local tools  {turn['local_tools']:>3}  {turn['local_chars']:>9,}",
        f"  MCP tools    {turn['mcp_tools']:>3}  {turn['mcp_chars']:>9,}",
        f"  server notes in the system prompt: {turn['system_notes_chars']:,} chars",
        "",
        *_server_table(turn, PARTS),
        "",
        f"Planner tool list: {planner['chars']:,} chars (~{planner['chars'] // 4:,} tokens)",
        f"  local tools  {planner['local_tools']:>3}  {planner['local_chars']:>9,}",
        f"  MCP tools    {planner['mcp_tools']:>3}  {planner['mcp_chars']:>9,}",
        f"  server notes stated once: {planner['notes_chars']:,} chars",
        "",
        *_server_table(planner, PLANNER_PARTS),
        "",
        f"run_in_environment lists {len(report['environment_skills'])} skills with their own environment."])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", action="store_true", help="print the numbers as JSON")
    args = parser.parse_args(argv)
    with offline_catalog() as catalog:
        report = measure(catalog)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
