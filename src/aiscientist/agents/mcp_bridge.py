"""Pinned MCP tool catalog and one-shot client, with no MCP dependency in the gateway.

The released common CLI owns stdio inside the image. Reviewed tools/list snapshots
let the planner start offline; server descriptions and results are data, never code
or execution policy. Domain adapters own dataset restrictions and deliverables.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

from .mcp_descriptions import sent_description
from .tool_schema import MCPInputSchema, REPORT_TOOL, TOOL_NAME

DEFAULT_CONFIG = Path(__file__).with_name("mcp_catalog") / "mcp_servers.json"
LOG = logging.getLogger(__name__)
NAME = TOOL_NAME

# Runs inside the pinned image. The common CLI returns structured JSON or a list
# of text blocks; an MCP is_error exits nonzero before any collector can run.
READ_RESULT = '''import json, os
from pathlib import Path
result = json.loads(Path(os.environ["AISCI_MCP_RESULT"]).read_text())
if isinstance(result, list):
    if not all(isinstance(item, str) for item in result):
        raise ValueError("MCP text blocks must be strings")
    blocks = result
    try:
        decoded = json.loads("".join(blocks))
    except ValueError:
        decoded = None
    result = decoded if isinstance(decoded, dict) else {"content": [{"type": "text", "text": item} for item in blocks]}
if not isinstance(result, dict):
    raise ValueError("MCP result must be an object or text blocks")
'''

JSON_COLLECT = READ_RESULT + '''
dest = Path(os.environ["AISCIENTIST_ARTIFACTS"]) / "mcp" / os.environ["AISCI_MCP_SERVER"]
dest.mkdir(parents=True, exist_ok=True)
full = dest / (os.environ["AISCI_MCP_TOOL"] + ".json")
full.write_text(json.dumps(result))
if len(json.dumps(result)) > 14000:
    result = {"response_omitted": True, "full_result": "mcp/" + os.environ["AISCI_MCP_SERVER"] + "/" + full.name}
print(json.dumps({"result": result}, separators=(",", ":")))
'''


@dataclass(frozen=True)
class PreparedCall:
    """What an adapter makes of one call. ``read_only``: deployment-named folders bound read-only into the
    job (an index the server reads in place). ``around``: a context manager factory run for the job's
    duration (the model relay that answers a curation's prompts). The model can set neither."""
    arguments: dict
    setup: str = ""
    collector: str = JSON_COLLECT
    tool_cache: bool = False
    context: dict = field(default_factory=dict)
    read_only: tuple = ()
    around: Any = None


@dataclass(frozen=True)
class Server:
    name: str
    version: str
    release_tag: str
    image: str
    entrypoint: str
    skill: str
    runs_on: str
    tools_sha256: str
    tools: tuple[dict, ...]
    adapter: str = "json"
    prefix: str = ""
    timeout: int = 15000
    resources: dict | None = None
    aliases: dict | None = None
    settings_env: tuple[str, ...] = ()
    # The server's own tool that writes the report of its results in a fixed format (its wire name),
    # or "": when a written report is wanted, the plan calls it instead of having the model write one.
    report: str = ""
    # The server's tools (wire names) that only read: no job that writes the server's state, no model
    # call on the user's account. A design or interpretation meeting's experts may call these.
    lookups: tuple[str, ...] = ()
    # The skill's standard outputs: the tool that computes a fresh result (``after``, a wire name) and
    # ``{wire name: step title}`` of the tools that each deliver one of its standard outputs from it.
    # A plan that runs ``after`` plans one step for each, unless the user ruled it out (Jin Li,
    # 2026-11-30: the Atlas plan for "show LRAT across cell types" had the dot plot only).
    outputs_after: str = ""
    outputs: tuple[tuple[str, str], ...] = ()
    # Where those steps go: "last", after the plan's last step on the server (the Atlas figures), or
    # "next", right after the step that runs ``after``, before any step reads its result (retigene-rag's
    # verify_genes: the agent reads the A genes in their papers before get_genes gives the final grades).
    outputs_at: str = "last"
    # ``{output tool: (wire names run in the same step)}``: tools whose work belongs to that step and must not
    # become a step of their own (retigene-rag's record_verdicts: the verdicts are written while the pages
    # verify_genes showed are still in the step; a step of its own wrote them from a summary, and quotes
    # copied from memory were refused). ``outputs_turns``: the Scientist's turns for a step that runs one of
    # these tools (0: the default), for a step that pages through a result and then records on it.
    outputs_with: tuple[tuple[str, tuple[str, ...]], ...] = ()
    outputs_turns: int = 0
    # The tools (wire names) of a ``gpu:scgpt`` server that need its GPU; its other tools run in a CPU job
    # (scgpt_compare reads the annotation's table and draws figures). Empty: every tool gets the GPU.
    gpu_tools: tuple[str, ...] = ()

    def planner_name(self, wire_name: str) -> str:
        return self.prefix + (self.aliases or {}).get(wire_name, wire_name)

    def needs_gpu(self, wire_name: str) -> bool:
        """Whether a call of this tool is placed on a GPU (``runs_on: gpu:scgpt``, and a GPU tool)."""
        return self.runs_on == "gpu:scgpt" and (not self.gpu_tools or wire_name in self.gpu_tools)

    def identity(self) -> dict:
        return {key: getattr(self, key) for key in
                ("name", "version", "release_tag", "image", "tools_sha256", "runs_on")}


def _local_schema(value: Any) -> list[str]:
    """Do not let JSON Schema resolution make network or filesystem requests."""
    refs = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"$ref", "$dynamicRef", "$id"} and (not isinstance(child, str) or not child.startswith("#")):
                raise ValueError("MCP schemas may reference only local fragments")
            if key in {"$ref", "$dynamicRef"}:
                refs.append(child)
            refs.extend(_local_schema(child))
    elif isinstance(value, list):
        for child in value:
            refs.extend(_local_schema(child))
    return refs


_MAX_STEP_TURNS = 24


def _standard_outputs(value: Any, wire_names: "set[str]", report: str) -> "tuple":
    """A server row's ``outputs``, checked: ``{"after": <tool>, "steps": {<tool>: <step title>}}``, and
    optionally ``"at": "last" | "next"`` (where the steps go, default "last"), ``"with": {<step tool>:
    [<tool>, ...]}`` (tools run in that step, never a step of their own) and ``"turns": <n>`` (the
    Scientist's turns for such a step). ``(after, steps, at, with, turns)``; ``("", (), "last", (), 0)``
    when the row declares none."""
    if value is None:
        return "", (), "last", (), 0
    if (not isinstance(value, dict) or not {"after", "steps"} <= set(value)
            or not set(value) <= {"after", "steps", "at", "with", "turns"}
            or value.get("at", "last") not in ("last", "next")):
        raise ValueError("Invalid MCP outputs")
    after, steps = value["after"], value["steps"]
    if not isinstance(after, str) or after not in wire_names:
        raise ValueError("Unknown MCP outputs tool")
    if (not isinstance(steps, dict) or not steps
            or any(not isinstance(title, str) or not title.strip() or len(title) > 80
                   for title in steps.values())):
        raise ValueError("Invalid MCP outputs steps")
    if set(steps) - wire_names or after in steps or (report and report in steps):
        raise ValueError("Unknown MCP outputs tool")
    together = value.get("with", {})
    if (not isinstance(together, dict) or set(together) - set(steps)
            or any(not isinstance(names, list) or not names or len(set(names)) != len(names)
                   or not all(isinstance(n, str) for n in names) for names in together.values())):
        raise ValueError("Invalid MCP outputs with")
    joined = [n for names in together.values() for n in names]
    if (len(set(joined)) != len(joined) or set(joined) - wire_names or after in joined
            or set(joined) & set(steps) or (report and report in joined)):
        raise ValueError("Unknown MCP outputs tool")
    turns = value.get("turns", 0)
    if type(turns) is not int or not 0 <= turns <= _MAX_STEP_TURNS or (turns and not together):
        raise ValueError("Invalid MCP outputs turns")
    return (after, tuple((name, " ".join(title.split())) for name, title in steps.items()),
            value.get("at", "last"), tuple((host, tuple(names)) for host, names in together.items()), turns)


def load_servers(path: Path | None = None) -> tuple[Server, ...]:
    """Read trusted deployment configuration and verify every catalog before use.

    No discovery network calls, moving image tags, arbitrary imports or commands.
    The existing image executor owns CPU/GPU isolation and skill policy.
    """
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.exceptions import Unresolvable
    from referencing.jsonschema import DRAFT202012
    from .atlas_expression import SKILL as ATLAS_SKILL
    from .retigene import SERVER as RETIGENE_SERVER, SKILL as RETIGENE_SKILL
    from .mcp_analysis import PREFIXES, validate_settings
    from .skills_registry import safe_path

    path = Path(path or os.environ.get("AISCIENTIST_MCP_CONFIG", DEFAULT_CONFIG))
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if set(cfg) != {"schema_version", "servers"} or cfg["schema_version"] != 1 or not isinstance(cfg["servers"], list):
        raise ValueError("Invalid MCP registry format")
    servers, names, tool_names, skills = [], set(), set(), set()
    required = {"name", "version", "release_tag", "image", "entrypoint", "skill", "runs_on", "tools_file", "tools_sha256"}
    optional = {"adapter", "prefix", "timeout", "resources", "aliases", "settings_env", "report", "lookups",
                "outputs", "gpu_tools"}
    for row in cfg["servers"]:
        if not isinstance(row, dict) or not required <= row.keys() or row.keys() - required - optional:
            raise ValueError("Invalid MCP server fields")
        for key in ("name", "entrypoint", "skill"):
            if not isinstance(row[key], str) or not re.fullmatch(NAME, row[key]):
                raise ValueError(f"Invalid MCP {key}")
        if row["name"] in names or row["skill"] in skills:
            raise ValueError("Duplicate MCP server or skill binding")
        if not isinstance(row["version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", row["version"]):
            raise ValueError("MCP version must be pinned")
        if row["release_tag"] != row["name"] + "-v" + row["version"]:
            raise ValueError("MCP release tag must match the server package and version")
        if not isinstance(row["image"], str) or not re.fullmatch(r"docker://[a-z0-9./_-]+@sha256:[a-f0-9]{64}", row["image"]):
            raise ValueError("MCP image must be pinned by sha256 digest")
        if (not isinstance(row["runs_on"], str) or not (re.fullmatch(r"hpc:[a-z][a-z0-9_-]*", row["runs_on"])
                or row["runs_on"] in {"gpu:scgpt", "inprocess"})):
            raise ValueError("MCP runs_on must be hpc:*, gpu:scgpt or inprocess")
        if row.get("adapter", "json") not in {"json", "atlas-expression", "retigene", "analysis"}:
            raise ValueError("Unknown MCP domain adapter")
        retigene_binding = (row["name"] == RETIGENE_SERVER or row["skill"] == RETIGENE_SKILL
                            or row.get("adapter") == "retigene")
        if retigene_binding and (row["name"] != RETIGENE_SERVER or row["skill"] != RETIGENE_SKILL
                                 or row.get("adapter") != "retigene"):
            raise ValueError("The retigene-rag server and skill require the retigene domain adapter")
        atlas_binding = (row["name"] == "atlas-expression-exploration" or row["skill"] == ATLAS_SKILL
                         or row.get("adapter") == "atlas-expression")
        if atlas_binding and (row["name"] != "atlas-expression-exploration" or row["skill"] != ATLAS_SKILL
                              or row.get("adapter") != "atlas-expression"):
            raise ValueError("Atlas server and skill require the Atlas domain adapter")
        analysis_binding = row["name"] in PREFIXES or row.get("adapter") == "analysis"
        if analysis_binding and (row["name"] not in PREFIXES or row.get("adapter") != "analysis"):
            raise ValueError("Analysis servers require the built-in analysis adapter")
        validate_settings(row["name"], row.get("settings_env", []))
        prefix = row.get("prefix", "")
        if not isinstance(prefix, str) or (prefix and not re.fullmatch(NAME, prefix)):
            raise ValueError("Invalid MCP planner prefix")
        if analysis_binding and not prefix.startswith("mcp_"):
            raise ValueError("Analysis planner prefix must start with mcp_ to preserve existing tools")
        timeout = row.get("timeout", 15000)
        if type(timeout) is not int or not 0 < timeout <= 86400:
            raise ValueError("Invalid MCP timeout")
        digest = row["tools_sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid MCP catalog sha256")
        raw = safe_path(path.parent, row["tools_file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("MCP tool catalog checksum mismatch")
        entries = json.loads(raw)
        if not isinstance(entries, list) or not entries:
            raise ValueError("MCP tool catalog must be a nonempty list")
        aliases = row.get("aliases", {})
        if not isinstance(aliases, dict) or any(not isinstance(name, str) or not re.fullmatch(NAME, name)
                                               for name in aliases.values()):
            raise ValueError("Invalid MCP planner aliases")
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"name", "description", "inputSchema"}:
                raise ValueError("Invalid MCP tool descriptor")
            name = entry["name"]
            planner_name = prefix + aliases.get(name, name) if isinstance(name, str) else ""
            if not isinstance(name, str) or not re.fullmatch(NAME, name) or not re.fullmatch(NAME, planner_name):
                raise ValueError("Invalid MCP tool name")
            if planner_name == REPORT_TOOL:
                raise ValueError("MCP planner name write_report is reserved for the gateway report step; use an alias")
            if planner_name in tool_names:
                raise ValueError("Duplicate MCP planner tool name")
            if not isinstance(entry["description"], str):
                raise ValueError("Invalid MCP tool description")
            schema = entry["inputSchema"]
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError("MCP inputSchema must be an object schema")
            refs = _local_schema(schema)
            Draft202012Validator.check_schema(schema)
            resolver = Registry().resolver_with_root(Resource.from_contents(schema, default_specification=DRAFT202012))
            for ref in refs:
                try:
                    resolver.lookup(ref)
                except Unresolvable as exc:
                    raise ValueError(f"Unresolved local MCP schema reference: {ref}") from exc
            tool_names.add(planner_name)
        if aliases.keys() - {tool["name"] for tool in entries}:
            raise ValueError("Unknown MCP alias tool")
        if "report" in row and row["report"] not in {tool["name"] for tool in entries}:
            raise ValueError("Unknown MCP report tool")
        lookups = row.get("lookups", [])
        if (not isinstance(lookups, list) or any(not isinstance(name, str) for name in lookups)
                or len(set(lookups)) != len(lookups)):
            raise ValueError("Invalid MCP lookups")
        if set(lookups) - {tool["name"] for tool in entries}:
            raise ValueError("Unknown MCP lookup tool")
        if row.get("report") in lookups:
            raise ValueError("An MCP server's report tool writes a report: it cannot be a lookup")
        resources = row.get("resources", {})
        if not isinstance(resources, dict) or resources.keys() - {t["name"] for t in entries}:
            raise ValueError("Unknown MCP resource override tool")
        for value in resources.values():
            if (not isinstance(value, list) or len(value) != 3
                    or any(type(v) is not int or v <= 0 for v in value[:2])
                    or not isinstance(value[2], str) or not re.fullmatch(r"\d{2,3}:[0-5]\d:[0-5]\d", value[2])):
                raise ValueError("Invalid MCP resource override")
        gpu_tools = row.get("gpu_tools", [])
        if (not isinstance(gpu_tools, list) or any(not isinstance(name, str) for name in gpu_tools)
                or len(set(gpu_tools)) != len(gpu_tools) or (gpu_tools and row["runs_on"] != "gpu:scgpt")):
            raise ValueError("Invalid MCP gpu_tools")
        if set(gpu_tools) - {tool["name"] for tool in entries}:
            raise ValueError("Unknown MCP gpu_tools tool")
        after, outputs, at, together, turns = _standard_outputs(
            row.get("outputs"), {tool["name"] for tool in entries}, row.get("report", ""))
        data = {key: value for key, value in row.items() if key not in {"tools_file", "outputs"}}
        data["lookups"] = tuple(lookups)
        data["gpu_tools"] = tuple(gpu_tools)
        data["outputs_after"], data["outputs"], data["outputs_at"] = after, outputs, at
        data["outputs_with"], data["outputs_turns"] = together, turns
        servers.append(Server(**data, tools=tuple(entries)))
        names.add(row["name"])
        skills.add(row["skill"])
    return tuple(servers)


_LOADED: dict[str, tuple[str, tuple[Server, ...]]] = {}


def configured_servers() -> tuple[Server, ...]:
    """The deployment's servers, loaded once per registry version.

    A registry that cannot be used (invalid, unreadable, or jsonschema missing) disables the
    MCP tools and is logged once; it never stops a run, the System page or any other tool.
    """
    path = Path(os.environ.get("AISCIENTIST_MCP_CONFIG") or DEFAULT_CONFIG)
    try:
        version = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        version = f"unreadable: {exc}"
    cached = _LOADED.get(str(path))
    if cached and cached[0] == version:
        return cached[1]
    try:
        servers = load_servers(path)
    except Exception as exc:  # ValueError, OSError, ImportError, SchemaError, JSON errors
        LOG.error("MCP tools disabled: the registry %s cannot be used: %s", path, exc)
        servers = ()
    _LOADED[str(path)] = (version, servers)
    return servers


def configured_tool_names() -> set[str]:
    return set(configured_tool_skills())


def configured_tool_skills() -> dict[str, str]:
    return {server.planner_name(tool["name"]): server.skill for server in configured_servers()
            for tool in server.tools}


def meeting_lookups() -> frozenset[tuple[str, str]]:
    """``(server, planner name)`` of every configured server's ``lookups``: the tools that only read,
    which a design or interpretation meeting's experts may call beside the literature tools."""
    return frozenset((server.name, server.planner_name(name)) for server in configured_servers()
                     for name in server.lookups)


def report_tools() -> dict[str, str]:
    """``{skill: planner name}`` of the tool each configured server offers to write the report of
    its results in a fixed format (the server row's ``report``), for the skills whose server has one.
    Such a report is the server's own code from the run's outputs, with no model-written text."""
    return {server.skill: server.planner_name(server.report) for server in configured_servers()
            if server.report}


@dataclass(frozen=True)
class StandardOutputs:
    """The standard outputs of one server's result, in planner names (``Server.outputs``)."""
    after: str
    steps: tuple[tuple[str, str, str], ...]    # (planner name, step title, what the tool does)
    tools: frozenset[str]                       # every planner name of the server but its report tool
    skill: str
    at: str = "last"                            # "last": after the plan's last step on the server; "next"
    # (output tool, tool run in its step, what that tool does): never a step of its own
    companions: tuple[tuple[str, str, str], ...] = ()
    turns: int = 0                              # the Scientist's turns for such a step (0: the default)


def standard_outputs() -> tuple[StandardOutputs, ...]:
    """The standard outputs of every configured server that declares them (``Server.outputs``)."""
    found = []
    for server in configured_servers():
        if not server.outputs_after:
            continue
        described = {tool["name"]: str(tool.get("description") or "") for tool in server.tools}
        found.append(StandardOutputs(
            after=server.planner_name(server.outputs_after),
            steps=tuple((server.planner_name(name), title, described.get(name, ""))
                        for name, title in server.outputs),
            tools=frozenset(server.planner_name(tool["name"]) for tool in server.tools
                            if tool["name"] != server.report),
            skill=server.skill, at=server.outputs_at,
            companions=tuple((server.planner_name(host), server.planner_name(name), described.get(name, ""))
                             for host, names in getattr(server, "outputs_with", ()) for name in names),
            turns=getattr(server, "outputs_turns", 0)))
    return tuple(found)


def outputs_note(server: Server) -> str:
    """The sentence of a server's note that names its standard outputs, or ``""``."""
    if not server.outputs_after:
        return ""
    names = [f"`{server.planner_name(name)}`" for name, _ in server.outputs]
    listed = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
    after = server.planner_name(server.outputs_after)
    together = "".join(
        f" (with {', '.join(f'`{server.planner_name(n)}`' for n in names)} in the same step)"
        for _, names in getattr(server, "outputs_with", ()))
    if getattr(server, "outputs_at", "last") == "next":
        return (f" Standard steps: a plan that runs `{after}` runs {listed}{together} on its result right after "
                "it, each as its own step, before any step that reads that result, unless the user ruled one out.")
    return (f" Standard outputs: a plan that runs `{after}` also "
            f"runs {listed}{together} on its result, each as its own step, unless the user ruled one out.")


def protected_skill_tools(skill: str) -> list[str]:
    from .atlas_expression import SKILL as ATLAS_SKILL
    names = [server.planner_name(tool["name"]) for server in configured_servers()
             if server.skill == skill for tool in server.tools]
    # Disabling registration, or a registry that cannot be loaded, must not reopen Atlas's
    # previously forbidden shell entry point, which would bypass its adapter's dataset allowlist.
    if skill == ATLAS_SKILL and not names:
        return ["Atlas MCP tools (the Atlas bridge is not configured)"]
    return names


def _record(ctx: Any, server: Server) -> None:
    from . import run_manifest
    identity = server.identity()
    def update(doc):
        used = doc.setdefault("mcp_servers", [])
        if identity not in used:
            used.append(identity)
    run_manifest.update(ctx, update)


def build_mcp_tools(executor: Any, environment_tool: Any, *, existing_names=(),
                    servers: tuple[Server, ...] | None = None) -> list:
    """Register reviewed schemas, retaining the existing skill policy and image runner.

    A server that cannot be offered (a name taken by another tool, a skill image that differs
    from the pinned one) is left out and logged; the rest of the catalog is unaffected.
    """
    from .research_harness import HarnessTool
    from .skills import get_skill

    servers = configured_servers() if servers is None else servers
    if not servers:
        return []
    from jsonschema import Draft202012Validator

    registered = set(existing_names) | {REPORT_TOOL}
    tools = []
    for server in servers:
        names = [server.planner_name(entry["name"]) for entry in server.tools]
        taken = sorted(set(names) & registered)
        if taken:
            LOG.error("MCP %s disabled: its tool names collide with existing planner tools: %s",
                      server.name, ", ".join(taken))
            continue
        registered.update(names)
        skill = get_skill(server.skill)
        if environment_tool is None or skill is None:
            continue
        if skill.image != server.image:
            LOG.error("MCP %s disabled: skill image differs from pinned server image", server.name)
            continue
        if server.adapter == "atlas-expression":
            from .atlas_expression import AtlasAdapter, atlases_available
            if not atlases_available():
                continue
            adapter = AtlasAdapter(planner_name=server.planner_name)
        elif server.adapter == "retigene":
            from .retigene import RetigeneAdapter, index_available
            if not index_available():
                continue
            adapter = RetigeneAdapter(planner_name=server.planner_name,
                                      tools=frozenset(tool["name"] for tool in server.tools))
        elif server.adapter == "analysis":
            from .mcp_analysis import AnalysisAdapter
            adapter = AnalysisAdapter(server)
        else:
            adapter = JsonAdapter()
        for entry in server.tools:
            schema = MCPInputSchema(copy.deepcopy(entry["inputSchema"]))
            # Atlas's existing typed API rejects unknown arguments. Other servers
            # keep their exact JSON Schema semantics, including permissive extras.
            if server.adapter in {"atlas-expression", "analysis"}:
                schema.setdefault("additionalProperties", False)
            validator = Draft202012Validator(schema)

            def invoke(args, ctx, *, s=server, e=entry, a=adapter, v=validator):
                if not isinstance(args, dict):
                    return {"status": "error", "error": "MCP arguments must be an object"}
                if s.adapter == "analysis":
                    try:
                        args = a.authoritative(args, ctx, e["name"], executor)
                    except (ValueError, TypeError, KeyError, OSError) as exc:
                        return {**a.failure({"status": "error", "error": f"Invalid MCP deployment settings: {exc}"}),
                                "mcp": s.identity()}
                error = next(v.iter_errors(args), None)
                if error is not None:
                    return {"status": "error", "error": "Invalid MCP arguments: " + error.message}
                try:
                    # Strict JSON also rejects NaN and Infinity before entering a job.
                    json.dumps(args, allow_nan=False)
                    prepared = (a.prepare(args, executor, ctx=ctx, tool=e["name"]) if s.adapter == "analysis"
                                else a.prepare(args, executor, tool=e["name"]))
                    encoded = json.dumps(prepared.arguments, allow_nan=False)
                    # Names this call's arguments, so a collector can keep each call in its own file.
                    call_id = hashlib.sha256(encoded.encode()).hexdigest()[:10]
                    command = (
                        'export AISCI_DATA_DIR="$AISCIENTIST_ENV_DIR" AISCI_EXECUTOR=inline\n'
                        f"export AISCI_MCP_SERVER={shlex.quote(s.name)} AISCI_MCP_TOOL={shlex.quote(e['name'])}"
                        f" AISCI_MCP_CALL={call_id}\n"
                        + prepared.setup +
                        'export AISCI_MCP_RESULT=$(mktemp "$AISCIENTIST_ENV_DIR/.mcp-result.XXXXXX")\n'
                        'trap \'rm -f "$AISCI_MCP_RESULT"\' EXIT\n'
                        f"aiscientist-mcp --server {shlex.quote(s.entrypoint)} --timeout {s.timeout} call "
                        f"{shlex.quote(e['name'])} {shlex.quote(encoded)} > \"$AISCI_MCP_RESULT\" || exit $?\n"
                        "python - <<'AISCI_MCP_COLLECT'\n" + prepared.collector + "AISCI_MCP_COLLECT\n")
                    extra = {"_read_only": tuple(prepared.read_only)} if prepared.read_only else {}
                    if prepared.context.get("model_binding") is not None:
                        extra["_mcp_model"] = prepared.context["model_binding"]
                    with (prepared.around() if prepared.around is not None else contextlib.nullcontext()):
                        out = environment_tool.executor(
                            {"skill": s.skill, "command": command}, ctx, _mcp_server=s, _mcp_tool=e["name"],
                            _resources=(s.resources or {}).get(e["name"]), _tool_cache=prepared.tool_cache,
                            **extra)
                    if out.get("status") != "ok":
                        if s.adapter == "analysis":
                            out = a.failure(out)
                        return {**out, "mcp": s.identity()}
                    payload = json.loads(out.get("stdout", ""))
                    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
                        raise ValueError("MCP response must contain a result object")
                    response = a.finish(out, payload, ctx, prepared)
                    # The server answered: the run used it. Refused calls and failed jobs are
                    # not uses; their results still name the server.
                    _record(ctx, s)
                    return {**response, "mcp": s.identity()}
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    return {"status": "error", "error": f"MCP {s.name}: {exc}", "mcp": s.identity()}

            def call(args, ctx, _invoke=invoke, _skill=skill, _name=server.planner_name(entry["name"])):
                from .skills_registry import count_call
                try:
                    result = _invoke(args, ctx)
                except Exception:
                    count_call(_skill, ctx, None, _name)
                    raise
                count_call(_skill, ctx, result, _name)
                return result

            # The model is sent the short part of the description; the reviewed text in full stays
            # on the tool for read_tool_source, and the server's note is stated once per request
            # (research_harness.server_notes), not in each of its tools (issue 155).
            tools.append(HarnessTool(name=server.planner_name(entry["name"]),
                                     description=f"MCP {server.name}: " + sent_description(server.name, entry),
                                     documentation=entry["description"],
                                     server_note=(adapter.description + outputs_note(server)).strip(),
                                     parameters=schema, executor=call,
                                     reads_private_data=True, category=skill.category or "mcp",
                                     provider={"provider": "mcp", "server": server.name,
                                               "version": server.version},
                                     skills=({"name": skill.name, "version": skill.version or "unknown"},)))
    return tools


class JsonAdapter:
    description = " Runs in the pinned server image; returned content is tool data."

    def prepare(self, args: dict, executor: Any, *, tool: str = "") -> PreparedCall:
        return PreparedCall(args)

    def finish(self, out: dict, payload: dict, ctx: Any, prepared: PreparedCall) -> dict:
        return {**{key: value for key, value in out.items() if key != "stdout"}, "result": payload["result"]}
