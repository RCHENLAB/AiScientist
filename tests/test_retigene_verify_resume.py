"""A retry of retigene-rag's verify step goes on where the earlier attempt stopped, instead of paging through
the A genes from offset 0 again.

Jin's production run c630bbd49119 (2026-12-06, v0.4.29): the verify step ran out of turns after four of six
pages, the Critic sent it back, and the retry started from the first page again. retigene-rag 0.0.10 keeps every
verdict record_verdicts accepted and lists such a gene as a line, but asks for ONE record_verdicts after the last
page, so an attempt that ends before it keeps nothing of what it read. The retry's brief now says which genes
have a verdict, which were read and lost, and at which offset to go on.
"""
from __future__ import annotations

import json

import pytest

from aiscientist.agents import mcp_bridge as bridge, retigene
from aiscientist.agents.research_harness import HarnessContext, HarnessTool, ResearchHarness
from aiscientist.agents.research_lab import LabConfig, ResearchLab
from aiscientist.agents.research_lab.models import CriticVerdict, LabRound
import test_retigene_adapter as adapter_tests

CID = "haploinsufficiency-039c430285ca"
GENES = ["PAX6", "PRPF31", "PRPF8", "PRPF4", "PRPH2", "OTX2", "CRX", "SOX2", "JAG1", "PAX2", "OPA1", "SHH",
         "FSCN2", "RP1", "IMPDH1"]


def page(offset: int, size: int = 3, judged: "set[str]" = frozenset(), **args) -> dict:
    """A verify_genes call as the harness records it: the bridge's response around the server's page."""
    genes = GENES[offset:offset + size]
    nxt = offset + size if offset + size < len(GENES) else None
    shown = [{"gene": g, "grade": "A", "recorded": "confirmed", "sentence_id": "1:2:0"} if g in judged
             else {"gene": g, "grade": "A", "claims": [{"pmid": "1", "passage": []}]} for g in genes]
    return {"tool": "verify_genes", "args": {"curation_id": CID, "offset": offset, **args}, "ok": True,
            "result": {"status": "ok", "result": {
                "curation_id": CID, "total": len(GENES), "offset": offset, "next_offset": nxt, "genes": shown,
                "recorded": {g: "confirmed" for g in genes if g in judged}}}}


def recorded(*genes: str, refused: "tuple[str, ...]" = ()) -> dict:
    return {"tool": "record_verdicts", "args": {"curation_id": CID, "verdicts": []}, "ok": True,
            "result": {"status": "ok", "result": {"curation_id": CID, "accepted": sorted(genes),
                                                  "refused": [{"gene": g, "why": "not verbatim"} for g in refused]}}}


def test_an_attempt_that_ended_before_recording_starts_again_and_records_as_it_goes():
    """Jin's run: four pages read, no record_verdicts: nothing was kept, so offset 0 is right, and the retry
    records every few pages."""
    note = retigene.resume_note([page(0), page(3), page(6), page(9)])
    assert note.startswith(f"Your earlier attempt read PAX6, PRPF31, PRPF8, PRPF4, PRPH2, OTX2, CRX, SOX2, JAG1, "
                           f"PAX2, OPA1, SHH with `verify_genes` for curation `{CID}` but ended before recording "
                           "a verdict on them, so that reading was not kept: read them again.")
    assert "Start `verify_genes` again at offset=0 and page on by next_offset" in note
    assert "Call `record_verdicts` for the genes you have read every two or three pages" in note


def test_a_retry_goes_on_after_the_genes_that_have_a_verdict():
    note = retigene.resume_note([page(0), page(3), page(6), recorded(*GENES[:9]), page(9)])
    assert (f"The server keeps the verdicts your earlier attempt recorded on 9 of the 15 genes of `verify_genes` "
            f"for curation `{CID}` (PAX6, PRPF31, PRPF8, PRPF4, PRPH2, OTX2, CRX, SOX2, JAG1)") in note
    assert "It read PAX2, OPA1, SHH with `verify_genes` but ended before recording a verdict on them" in note
    assert "Go on with `verify_genes` at offset=9, not 0, and page on by next_offset until it is null." in note
    assert "every two or three pages" in note


def test_genes_shown_as_recorded_lines_count_as_judged_and_a_refused_verdict_does_not():
    # A second attempt that began at 0: the nine judged genes came back as lines, PAX2 was refused.
    calls = [page(0), page(3), page(6), recorded(*GENES[:9]),
             page(0, size=11, judged=set(GENES[:9])), recorded("OPA1", refused=("PAX2",))]
    note = retigene.resume_note(calls)
    assert "recorded on 10 of the 15 genes" in note and "It read PAX2 with `verify_genes`" in note
    assert "Go on with `verify_genes` at offset=9, not 0," in note


def test_pages_read_and_recorded_go_on_at_the_first_unread_page():
    note = retigene.resume_note([page(0), page(3), recorded(*GENES[:6])])
    assert "Go on with `verify_genes` at offset=6, not 0," in note and "It read" not in note
    assert note.endswith("After the last page, call `record_verdicts` with the genes you read in this attempt.")


def test_every_gene_with_a_verdict_reads_only_what_the_critique_names():
    note = retigene.resume_note([page(0, size=5), page(5, size=5), page(10, size=5), recorded(*GENES)])
    assert note == (f"Your earlier attempt at this step read every page of `verify_genes` for curation `{CID}` and "
                    "recorded a verdict on all 15 genes; the server keeps them. Do not page through `verify_genes` "
                    "again: read again only the genes the reviewer's critique names, with `verify_genes` "
                    "genes=<their symbols> (it shows a gene whole even when it has a verdict), and call "
                    "`record_verdicts` with those genes alone: a later verdict replaces the earlier one.")


def test_the_note_names_the_grades_it_paged():
    note = retigene.resume_note([page(0, grades="A,B")])
    assert f"`verify_genes` for curation `{CID}` (grades=A,B)" in note


@pytest.mark.parametrize("calls", [
    [],
    [{"tool": "get_genes", "args": {"curation_id": CID}, "ok": True, "result": {"status": "ok", "result": {}}}],
    [dict(page(0), ok=False)],                                     # the call failed
    [dict(page(0), result={"status": "error", "error": "the Slurm job ended"})],
    [page(0, genes="JAG1")],                                       # a gene read by name is not a page
])
def test_no_note_without_a_page_of_the_list(calls):
    assert retigene.resume_note(calls) == ""


# --- the lab: the note goes into the brief of the step sent back --------------------------------------------

OBJ = {"type": "object", "additionalProperties": False}
VERIFY_TOOLS = [
    {"name": "verify_genes", "description": "Read a completed curation's A genes in their papers.", "inputSchema": {
        **OBJ, "properties": {"curation_id": {"type": "string"}, "grades": {"type": "string", "default": "A"},
                              "genes": {"type": "string", "default": ""}, "offset": {"type": "integer", "default": 0}},
        "required": ["curation_id"]}},
    {"name": "record_verdicts", "description": "Keep your verdicts.", "inputSchema": {
        **OBJ, "properties": {"curation_id": {"type": "string"},
                              "verdicts": {"type": "array", "items": {"type": "object"}}},
        "required": ["curation_id", "verdicts"]}},
]


@pytest.fixture
def registry(tmp_path, monkeypatch, skill_release):
    """retigene-rag configured with verify_genes and record_verdicts, as 0.0.10 is."""
    monkeypatch.setattr(adapter_tests, "TOOLS", adapter_tests.TOOLS + VERIFY_TOOLS)
    monkeypatch.setenv("AISCIENTIST_MCP_CONFIG", str(adapter_tests.write_config(tmp_path)))
    monkeypatch.setenv("AISCIENTIST_RETIGENE_INDEX", adapter_tests.INDEX)
    adapter_tests.write_skill(tmp_path / "skills")
    skill_release(tmp_path / "skills")


def _round(step: str, calls: list) -> LabRound:
    return LabRound(1, 1, step, "Scientist", {"steps": calls}, CriticVerdict.from_dict({"verdict": "revise"}))


def test_the_lab_reads_only_the_same_steps_earlier_attempts(registry):
    step = "**Read the A genes in their papers** — Run `verify_genes` on the result of `submit_curation`."
    other = "**Gene table** — Run `get_genes`."
    note = ResearchLab._verify_resume_note(step, [_round(other, [page(0), page(3)]), _round(step, [page(0)])])
    assert "read PAX6, PRPF31, PRPF8 with `verify_genes`" in note and "PRPF4" not in note
    assert ResearchLab._verify_resume_note(step, [_round(other, [page(0)])]) == ""


def test_no_note_on_a_deployment_without_retigene_rag(monkeypatch):
    monkeypatch.setattr(bridge, "configured_servers", lambda: ())
    assert ResearchLab._verify_resume_note("s", [_round("s", [page(0)])]) == ""


STEP = (f"**Read the A genes in their papers and record a verdict on each** — Run `verify_genes` on curation "
        f"`{CID}`. In the same step, run `record_verdicts`.")


@pytest.mark.parametrize("planner", ["linear", "dag"])
def test_the_retry_is_told_to_record_as_it_goes_and_then_goes_on(registry, planner):
    """First attempt: four pages, no record (as in Jin's run). Second: told so, it reads all five pages and records
    every few pages. The server's verdicts outlive the attempts, as retigene-rag's verdicts.json does."""
    judged: set[str] = set()
    briefs: list[str] = []

    def verify_genes(args, _ctx):
        off = int(args.get("offset") or 0)
        call = page(off, judged=judged)
        return call["result"]

    def record_verdicts(args, _ctx):
        genes = [v["gene"] for v in args.get("verdicts") or []]
        judged.update(genes)
        return recorded(*genes)["result"]

    tools = [HarnessTool(t["name"], t["description"], t["inputSchema"], run)
             for t, run in zip(VERIFY_TOOLS, (verify_genes, record_verdicts))]

    def call(name, args):
        return {"content": "", "tool_calls": [{"id": f"c{len(briefs)}", "type": "function", "function": {
            "name": name, "arguments": json.dumps(args)}}]}

    def chat(messages, _tools):
        brief = next(m["content"] for m in messages if m.get("role") == "user")
        if not briefs or briefs[-1] != brief:
            briefs.append(brief)
        done = sum(1 for m in messages if m.get("role") == "tool")
        if len(briefs) == 1:                          # pages 0, 3, 6, 9; then the turns run out
            return call("verify_genes", {"curation_id": CID, "offset": 3 * done}) if done < 4 else \
                call("finish", {"answer": "Read 12 of the 15 genes."})
        script = [("verify_genes", 0), ("verify_genes", 3), ("record", 6), ("verify_genes", 6),
                  ("verify_genes", 9), ("verify_genes", 12), ("record", 15)]
        if done < len(script):
            name, n = script[done]
            if name == "record":
                upto = GENES[:n]
                return call("record_verdicts", {"curation_id": CID, "verdicts": [
                    {"gene": g, "verdict": "confirmed"} for g in upto if g not in judged]})
            return call("verify_genes", {"curation_id": CID, "offset": n})
        return call("finish", {"answer": "All 15 A genes confirmed."})

    def complete(messages):
        system = messages[0]["content"]
        if "dependency DAG" in system:
            return json.dumps([{"id": "s1", "depends_on": []}])
        if "alternative ways to accomplish" in system:
            return "[]"
        if "Principal Investigator of a bioinformatics lab" in system:
            return json.dumps({"agenda": [STEP]})
        if "filling in a form" in system:
            return json.dumps([{"step": 1, "settings": {}}])
        if "rigorous scientific Critic" in system:
            if len(judged) < len(GENES):
                return json.dumps({"verdict": "revise", "score": 0.4,
                                   "critique": "Only 12 of the 15 A genes were read, and no verdict was recorded."})
            return json.dumps({"verdict": "accept", "score": 0.9, "critique": "every A gene has a verdict"})
        return "FINAL REPORT"

    lab = ResearchLab(HarnessContext(tunnel_port=1, model="m"),
                      LabConfig(plan_yaml=True, plan_review=False, auto_select_skill=False, mode="single",
                                planner=planner),
                      complete_fn=complete, scientist=ResearchHarness(catalog=tools, chat_fn=chat))
    events: list = []
    result = lab.run("What are haploinsufficient genes in RetiGene papers?", events.append)
    assert "Your earlier attempt" not in briefs[0]
    assert ("Your earlier attempt read PAX6, PRPF31, PRPF8, PRPF4, PRPH2, OTX2, CRX, SOX2, JAG1, PAX2, OPA1, SHH "
            f"with `verify_genes` for curation `{CID}` but ended before recording a verdict on them") in briefs[1]
    assert "Call `record_verdicts` for the genes you have read every two or three pages" in briefs[1]
    assert judged == set(GENES) and result.accepted_steps == 1
