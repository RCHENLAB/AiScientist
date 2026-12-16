"""Planner bridge to the pinned retigene-rag MCP image, through run_in_environment.

The server looks genes up in the RetiGene gene table (RCHENLAB/AiScientist issue 124), searches the
RetiGene papers, runs a corpus-wide gene curation (issue 95) and reads a gene-mechanism table built from the
papers (issue 152, item 6). Its index is read in place: the deployment names its HPC3 copy (``AISCIENTIST_RETIGENE_INDEX``), which
the job binds read-only. The curation reads with the model of the user's session: the job sends each
prompt back to the gateway (``RETIGENE_PROVIDER=relay``), which answers it with that session's model and
records it against the user's usage (``gateway/mcp_model_relay``); so does a build of the gene-mechanism
table. No key and no model address enters the job. The model's replies are kept in the user's tool cache,
so a question asked again reads nothing twice; the curation's tables and report, and a built table, are
copied into the run's results under ``retigene/``.
"""
from __future__ import annotations

import dataclasses
import math
import os
import posixpath
import shlex
from typing import Any, Callable

from .mcp_bridge import READ_RESULT, PreparedCall

SKILL = "query-retigene-papers-with-aiscientist-mcp"
SERVER = "retigene-rag"
#: The server's tool (wire name) that runs the curation, the one call that spends money on a priced key.
CURATION = "submit_curation"
# The cap a plan's curation is approved with on a priced key (RCHENLAB/AiScientist issue 179): the upper
# end of the server's own estimate with this headroom, rounded up to CAP_STEP_USD, never below MIN_CAP_USD
# and never past what is left of the user's budget.
CAP_HEADROOM = 1.5
CAP_STEP_USD = 0.05
MIN_CAP_USD = 0.50
# The tools whose model calls the gateway answers through the session's relay.
RELAYED = frozenset({"submit_curation", "build_mechanism_table"})
BUILD_CAP_USD = 3.0  # build_mechanism_table's own default max_cost_usd (retigene-rag 0.0.11)

# The collector's transport bound (the bridge's 14,000 characters) and the search pages that fit in it.
MAX_SENTENCE_LINES = 40
MAX_EVIDENCE_ROWS = 20
MAX_GENE_ROWS = 100
MAX_TABLE_ROWS = 40
# search_passages returns at most 10 passages (its description says so to the model and the planner), but
# 5 when top_k is not given: the bridge asks for the 10, and the collector's bound fits them.
MAX_PASSAGES = 10

# Runs inside the image after a successful CLI call. Only deliverables enter artifacts/, which the executor
# mirrors to the website; every server path in the result is named by where the run's results keep it.
COLLECT = READ_RESULT + '''import shutil
root = Path(os.environ["AISCI_DATA_DIR"]) / "retigene-rag"
dest = Path(os.environ["AISCIENTIST_ARTIFACTS"]) / "retigene"
names = [(str(root), "retigene"), (str(root.resolve()), "retigene")]
for var, label in (("RETIGENE_INDEX", "the RetiGene index"), ("RETIGENE_CACHE", "the reply cache"),
                   ("RETIGENE_RELAY_DIR", "the model relay"), ("AISCIENTIST_TOOL_CACHE", "the tool cache"),
                   ("AISCIENTIST_ENV_DIR", "the server folder")):
    if os.environ.get(var):
        names += [(os.environ[var], label), (str(Path(os.environ[var]).resolve()), label)]
names.sort(key=lambda pair: len(pair[0]), reverse=True)
def shown(value):
    if isinstance(value, dict):
        return {k: shown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shown(v) for v in value]
    if isinstance(value, str):
        for path, label in names:
            if path and path in value:
                value = value.replace(path, label)
    return value
result = shown(result)
cid = result.get("curation_id")
if isinstance(cid, str) and cid and "/" not in cid and cid not in (".", ".."):
    folder = root / cid
    for name in ("genes.csv", "sentences.csv", "report.md", "verdicts.json"):
        source = folder / name
        if source.is_file() and not source.is_symlink():
            target = dest / cid / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
bid = result.get("build_id")
if isinstance(bid, str) and bid.startswith("mech-") and "/" not in bid and result.get("state") == "COMPLETED":
    folder = root / "relations" / bid
    for name in ("gene_mechanism.tsv", "gene_mechanism_evidence.tsv", "gene_mechanism.json"):
        source = folder / name
        if source.is_file() and not source.is_symlink():
            target = dest / "relations" / bid / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    result["files"] = "retigene/relations/" + bid + "/"
dest.mkdir(parents=True, exist_ok=True)
# One file per call (AISCI_MCP_CALL names its arguments): a later call of the same tool, by the plan
# or by a meeting's expert, keeps its own result beside this one instead of replacing it.
full = dest / (os.environ["AISCI_MCP_TOOL"] + "-" + os.environ["AISCI_MCP_CALL"] + ".json")
full.write_text(json.dumps(result))
def size():
    return len(json.dumps(result))
# What the model reads of one result, in characters (``most`` for the whole of it). Ten passages of about
# 300 words need more than other results, and still fit in what the Scientist is fed of one result (24,000).
bound, most = (22000, 23000) if os.environ["AISCI_MCP_TOOL"] == "search_passages" else (12000, 14000)
for key in ("rows", "passages", "curations", "genes"):
    items = result.get(key)
    if isinstance(items, list) and size() > bound:
        kept, budget = [], bound - (size() - len(json.dumps(items)))
        for item in items:
            budget -= len(json.dumps(item)) + 2
            if budget < 0:
                break
            kept.append(item)
        result[key] = kept
        result[key + "_omitted"] = len(items) - len(kept)
        result["full_result"] = "retigene/" + full.name
        if key == "genes" and kept and isinstance(result.get("offset"), int) and "next_offset" in result:
            # A verify_genes page cut short: the next page starts at the first gene left out, so the
            # agent reads every gene (it pages by next_offset).
            result["next_offset"] = result["offset"] + len(kept)
lines = result.get("sentences")
if isinstance(lines, str) and size() > bound:
    rows = lines.split("\\n")
    keep = rows[:]
    while keep and size() - len(json.dumps(lines)) + len(json.dumps("\\n".join(keep))) > bound:
        keep.pop()
    result["sentences"] = "\\n".join(keep)
    result["sentences_omitted"] = len(rows) - len(keep)
    result["full_result"] = "retigene/" + full.name
if isinstance(result.get("markdown"), str) and size() > most:
    result["markdown"] = result["markdown"][:8000] + "\\n... (the whole report is in retigene/" + str(cid) + "/report.md)"
if size() > most:
    result = {k: result[k] for k in ("curation_id", "build_id", "state", "error", "files")
              if k in result and len(json.dumps(result[k])) < 1000}
    result.update(response_omitted=True, full_result="retigene/" + full.name)
print(json.dumps({"result": result}, separators=(",", ":")))
'''


def configured_index() -> str:
    """The HPC3 path of the RetiGene index the deployment names (``AISCIENTIST_RETIGENE_INDEX``: a folder
    with ``mechanism_cache/sentences.jsonl``, ``chunks.jsonl``, ``chunk_vecs.npy``, ``manifest.csv`` and
    ``hgnc_complete_set.txt``, and for the gene lookups a RetiGene release
    ``gene_table/Full_gene_table_v<version>.tsv``), or "" when none is named. Only an absolute path is taken."""
    path = os.environ.get("AISCIENTIST_RETIGENE_INDEX", "").strip()
    return posixpath.normpath(path) if path.startswith("/") else ""


def index_available() -> bool:
    return bool(configured_index())


def _server_result(call: dict) -> dict:
    """The server's own result inside a call as the harness records it (the bridge wraps it as ``result``)."""
    out = call.get("result")
    if isinstance(out, dict) and isinstance(out.get("result"), dict):
        out = out["result"]
    return out if isinstance(out, dict) else {}


def estimate_arguments(settings: "dict | None", question: str) -> dict:
    """The arguments of the server's own estimate (``estimate_only=true``) for a planned curation: the plan
    step's question and terms, else the run's question and the server's own floor terms. The estimate
    depends on the terms, the models and the corpus, not on the question's wording."""
    s = settings if isinstance(settings, dict) else {}
    q = " ".join(str(s.get("question") or question or "").split())[:2000]
    args: dict[str, Any] = {"question": q or "Which genes do the papers report as haploinsufficient?",
                            "estimate_only": True}
    terms = s.get("terms")
    if isinstance(terms, list):
        kept = [" ".join(str(t).split()) for t in terms if isinstance(t, (str, int, float))]
        if any(kept):
            args["terms"] = [t for t in kept if t]
    return args


def _pair(value: Any) -> "list[float] | None":
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = [value, value]
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)):
        return [float(value[0]), float(value[1])]
    return None


def estimate_summary(output: Any) -> dict:
    """What the plan card says about a curation, from the result of ``submit_curation(estimate_only=true)``
    as the bridge returns it: ``state`` "ESTIMATE" with the genes, model calls, tokens, USD and minutes as
    low-high pairs; "REUSED" when the user's identical curation exists already (no model call); "ERROR"
    with ``error`` when there is no estimate. Pure."""
    out = output if isinstance(output, dict) else {}
    result = out.get("result") if isinstance(out.get("result"), dict) else {}
    failed = str(out.get("status", "ok")).lower() != "ok" or result.get("error") or out.get("error")
    if failed:
        why = str(result.get("error") or out.get("error") or "the estimate failed")
        return {"state": "ERROR", "error": " ".join(why.split())[:400]}
    est = result.get("estimate") if isinstance(result.get("estimate"), dict) else {}
    summary: dict[str, Any] = {"state": "REUSED" if result.get("reused") else "ESTIMATE"}
    if isinstance(result.get("curation_id"), str):
        summary["curation_id"] = result["curation_id"]
    for key in ("genes", "sentences"):
        if isinstance(est.get(key), int):
            summary[key] = est[key]
    for key in ("calls", "input_tokens", "output_tokens", "cost_usd", "minutes"):
        pair = _pair(est.get(key))
        if pair is not None:
            summary[key] = pair
    if summary["state"] == "ESTIMATE" and "cost_usd" not in summary:
        return {"state": "ERROR", "error": "the server returned no cost estimate"}
    return summary


def approved_cap(high: float, budget: "float | None") -> float:
    """USD a curation whose estimate ends at ``high`` is approved to spend: ``high`` with CAP_HEADROOM,
    rounded up to CAP_STEP_USD, at least MIN_CAP_USD, at most ``budget`` (what is left of the user's)."""
    steps = math.ceil(max(0.0, float(high)) * CAP_HEADROOM / CAP_STEP_USD - 1e-9)
    cap = max(steps * CAP_STEP_USD, MIN_CAP_USD)
    if budget is not None:
        cap = min(cap, max(0.0, float(budget)))
    return round(cap, 2)


def _listed(genes: "list[str]", limit: int = 20) -> str:
    return ", ".join(genes[:limit]) + (" …" if len(genes) > limit else "")


def resume_note(calls: "list[dict]", *, verify: str = "verify_genes", record: str = "record_verdicts") -> str:
    """What the brief of a step sent back says about the genes its earlier attempts read with ``verify``, or ""
    when they never paged through it. ``calls``: the step's earlier tool calls, oldest first, as the harness
    records them; ``verify`` and ``record``: the planner names of verify_genes and record_verdicts.

    The server keeps every verdict record_verdicts accepted and lists a gene that has one as a line, but a
    retry still began at offset 0, and an attempt that ended before its one record_verdicts call kept nothing of
    what it read (Jin's production run of 2026-12-06: the step ran out of turns after four of six pages and the
    retry started from the first page). The note says where to go on: at the first gene without a verdict, or,
    when every gene has one, only at the genes the reviewer names. Pure: no tool call."""
    pages: list[tuple[str, str, int, list[str], "int | None", int]] = []
    judged: dict[str, set[str]] = {}
    for call in calls or []:
        if not isinstance(call, dict) or not call.get("ok"):
            continue
        tool = str(call.get("tool") or "")
        if tool not in (verify, record):
            continue
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        out = _server_result(call)
        outer = call.get("result") if isinstance(call.get("result"), dict) else {}
        cid = str(out.get("curation_id") or args.get("curation_id") or "")
        if not cid or out.get("error") or str(outer.get("status", "ok")).lower() == "error":
            continue
        have = judged.setdefault(cid, set())
        if tool == record:
            have.update(str(g) for g in out.get("accepted") or [])
            continue
        shown = [g for g in out.get("genes") or [] if isinstance(g, dict) and g.get("gene")]
        have.update(str(g["gene"]) for g in shown if "recorded" in g and "claims" not in g)
        have.update(str(g) for g in (out.get("recorded") or {}))
        offset, total = out.get("offset"), out.get("total")
        if str(args.get("genes") or "").strip() or not isinstance(offset, int) or not isinstance(total, int):
            continue    # genes read by name are not a page of the list
        grades = str(args.get("grades") or "A").replace(" ", "").upper()
        nxt = out.get("next_offset")
        pages.append((cid, grades, offset, [str(g["gene"]) for g in shown],
                      nxt if isinstance(nxt, int) else None, total))
    if not pages:
        return ""
    cid, grades = pages[-1][0], pages[-1][1]
    same = [p for p in pages if p[0] == cid and p[1] == grades]
    total = same[-1][5]
    at: dict[int, str] = {}
    for _, _, offset, genes, _, _ in same:
        for i, gene in enumerate(genes):
            at.setdefault(offset + i, gene)
    done = judged.get(cid, set())
    start = next((i for i in range(total) if at.get(i) not in done), total)
    kept = [at[i] for i in sorted(at) if at[i] in done]
    lost = [at[i] for i in sorted(at) if at[i] not in done]
    which = f"`{verify}` for curation `{cid}`" + (f" (grades={grades})" if grades != "A" else "")
    if start >= total:
        return (f"Your earlier attempt at this step read every page of {which} and recorded a verdict on all "
                f"{total} genes; the server keeps them. Do not page through `{verify}` again: read again only "
                f"the genes the reviewer's critique names, with `{verify}` genes=<their symbols> (it shows a gene "
                f"whole even when it has a verdict), and call `{record}` with those genes alone: a later verdict "
                "replaces the earlier one.")
    said = []
    if kept:
        said.append(f"The server keeps the verdicts your earlier attempt recorded on {len(kept)} of the {total} "
                    f"genes of {which} ({_listed(kept)}); `{verify}` lists each of them as a line.")
    if lost:
        who, where = ("It", f"`{verify}`") if kept else ("Your earlier attempt", which)
        them = "it" if len(lost) == 1 else "them"
        said.append(f"{who} read {_listed(lost)} with {where} but ended before recording a verdict on {them}, "
                    f"so that reading was not kept: read {them} again.")
    if not said:
        return ""
    said.append((f"Go on with `{verify}` at offset={start}, not 0," if start else f"Start `{verify}` again at offset=0")
                + " and page on by next_offset until it is null.")
    said.append(f"Call `{record}` for the genes you have read every two or three pages, not only after the "
                "last page, so that what you read is kept if the step ends early." if lost else
                f"After the last page, call `{record}` with the genes you read in this attempt.")
    return " ".join(said)


class RetigeneAdapter:
    """retigene-rag's bindings and outputs; transport and tool schemas live in mcp_bridge."""

    def __init__(self, *, planner_name: Callable[[str], str], tools: "set[str] | frozenset[str]" = frozenset()):
        search = " / ".join(planner_name(n) for n in ("search_sentences", "search_passages"))
        tables = ", ".join(planner_name(n) for n in ("get_genes", "get_evidence", "evaluate"))
        lookups = " / ".join(planner_name(n) for n in ("get_gene", "find_genes"))
        # The server's note: stated once in the Scientist's system prompt and once in the planner's
        # tool list whenever one of its tools is offered (research_harness.server_notes), so every
        # word here is sent on every such turn: keep it this short. The agent's own reading of the A
        # genes in their papers (verify_genes, record_verdicts) is named only where the pinned server
        # has it (retigene-rag 0.0.8 on).
        verify = (f"{planner_name('verify_genes')} every page, then {planner_name('record_verdicts')} "
                  "(read each A gene's claim in its paper yourself) -> "
                  if {"verify_genes", "record_verdicts"} <= set(tools) else "")
        answer = ", answer by final_grade" if verify else ""
        # The gene-mechanism table (retigene-rag 0.0.11 on), named only where the pinned server has it.
        mechanisms = (f"Which genes the papers state HI, dominant-negative, gain- or loss-of-function for: "
                      f"{planner_name('find_mechanisms')} (takes RetiGene's filters) / "
                      f"{planner_name('get_mechanism_evidence')}, a table built once, no model call; "
                      f"{planner_name('build_mechanism_table')} only when the user asks to build it. "
                      if {"find_mechanisms", "build_mechanism_table"} <= set(tools) else "")
        self.description = (
            f" RetiGene's own record of a gene (status, inheritance, phenotypes, diseases, key papers): "
            f"{lookups}, exact, no model call. What the papers say: {search} -> "
            f"{planner_name('read_passage')}; quote each claim's sentence verbatim with PMID and page. "
            f"{mechanisms}Every gene the papers report as haploinsufficient: one {planner_name('submit_curation')} "
            "step, estimate_only false unless the user asks for an estimate alone, no max_cost_usd unless the "
            "user names an amount (the plan shows its estimate and sets its cap from it for approval; it "
            "returns when the curation ends) -> "
            f"{verify}{tables}{answer} -> {planner_name('write_report')} "
            "if asked. "
            "The curation reads with this session's own model, on the user's own key or cluster model, "
            "in their usage; tables and report in retigene/<curation_id>/.")

    def prepare(self, args: dict, executor: Any, *, tool: str = "") -> PreparedCall:
        index = configured_index()
        if not index:
            raise ValueError("The RetiGene index is not set up on this deployment (AISCIENTIST_RETIGENE_INDEX)")
        args = dict(args)
        if tool == "search_sentences":
            args["limit"] = max(1, min(int(args.get("limit") or MAX_SENTENCE_LINES), MAX_SENTENCE_LINES))
        elif tool == "search_passages":
            args["top_k"] = max(1, min(int(args.get("top_k") or MAX_PASSAGES), MAX_PASSAGES))
        elif tool == "get_evidence":
            args["limit"] = max(1, min(int(args.get("limit") or MAX_EVIDENCE_ROWS), MAX_EVIDENCE_ROWS))
        elif tool in ("find_genes", "find_mechanisms"):
            args["limit"] = max(1, min(int(args.get("limit") or MAX_TABLE_ROWS), MAX_TABLE_ROWS))
        elif tool == "get_mechanism_evidence":
            args["limit"] = max(1, min(int(args.get("limit") or MAX_EVIDENCE_ROWS), MAX_EVIDENCE_ROWS))
        elif tool == "get_genes":
            args["top"] = max(1, min(int(args.get("top") or MAX_GENE_ROWS), MAX_GENE_ROWS))
        elif tool == "evaluate" and str(args.get("reference") or "").strip():
            # The job can read only its own folders; a reference path would name a file outside them.
            raise ValueError("evaluate scores against the bundled curator reference only: leave reference empty")
        setup = (f"export RETIGENE_INDEX={shlex.quote(index)}\n"
                 'if [ -n "${AISCIENTIST_TOOL_CACHE:-}" ]; then\n'
                 '  export RETIGENE_CACHE="$AISCIENTIST_TOOL_CACHE/retigene-rag/cache"\n'
                 'else\n'
                 '  export RETIGENE_CACHE="$AISCIENTIST_ENV_DIR/retigene-rag-cache"\n'
                 'fi\n')
        around = None
        context: dict[str, Any] = {}
        if tool in RELAYED:
            relay = getattr(executor, "model_relay", None)
            if relay is None:
                what = "curation" if tool == "submit_curation" else "table build"
                raise ValueError(f"This session cannot answer the {what}'s model calls (no HPC3 session or "
                                 f"no model): the {what} was not started")
            call = relay.open("retigene")
            b = call.binding
            setup += (f"export RETIGENE_PROVIDER=relay RETIGENE_RELAY_DIR={shlex.quote(call.folder)}\n"
                      f"export RETIGENE_CHECK_MODEL={shlex.quote(b.model)} RETIGENE_REVIEW_MODEL={shlex.quote(b.model)}\n"
                      f"export RETIGENE_PRICE_IN={b.rates[0]!r} RETIGENE_PRICE_OUT={b.rates[1]!r}\n")
            if tool == "build_mechanism_table":
                # The server's own defaults when the call names none: an estimate, and its default cap (a
                # curation's absent cap is the budget's, below).
                args.setdefault("estimate_only", True)
                args.setdefault("max_cost_usd", BUILD_CAP_USD)
            if b.cap is not None:
                # Never past what is left of the user's budget. 0 is the server's "no limit": a plan that
                # carried it (or nothing a number can be read from) gets the budget's cap instead, so the
                # server's own cost check stops the curation at that cap (RCHENLAB/AiScientist issue 179).
                try:
                    asked = float(args.get("max_cost_usd") or 0)
                except (TypeError, ValueError):
                    asked = 0.0
                args["max_cost_usd"] = round(min(asked, b.cap) if asked > 0 else b.cap, 4)
                # The platform stops answering the job's prompts at the same figure: a curation approved
                # with the plan up to a cap never spends past it (issue 179), whatever its estimate said.
                call.binding = b = dataclasses.replace(b, cap=args["max_cost_usd"])
            if not args.get("estimate_only"):
                around = call.serving
            context = {"model": b.model, "metered": b.metered, "relay": call}
        return PreparedCall(args, setup, COLLECT, tool_cache=True, read_only=(index,), around=around,
                            context=context)

    def finish(self, out: dict, payload: dict, ctx: Any, prepared: PreparedCall) -> dict:
        from . import run_manifest
        result = payload["result"]
        index = result.get("index")
        if isinstance(index, dict):
            recorded = {k: index[k] for k in ("dataset", "version", "version_uuid", "fingerprint") if k in index}
            run_manifest.update(ctx, lambda doc: doc.update(retigene_index=recorded))
        reserved = {"status", "error", "stdout", "stderr", "returncode", "artifacts", "provenance",
                    "environment", "execution_mode", "skill", "mcp"}
        response = {**{k: v for k, v in out.items() if k != "stdout"},
                    "result": {k: v for k, v in result.items() if k not in reserved}}
        if result.get("error"):
            response["result"]["error"] = result["error"]
        relay = prepared.context.get("relay")
        stats = getattr(relay, "stats", None)
        if stats is not None and stats.stopped:
            response["relay_stopped"] = stats.stopped
        if result.get("state") in {"FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY"}:
            response.update(status="error", error=f"The curation ended in {result['state']}: "
                                                  f"{result.get('error') or 'see curation_status'}")
        return response
