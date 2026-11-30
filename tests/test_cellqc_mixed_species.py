"""CellQC over several libraries of two species: the defects the website test of RCHENLAB #147 found
on v0.4.25 (RCHENLAB/AiScientist issue 154, item 1). The test data is two mouse libraries
(Sample1_WT, Sample2_Ddx41) and one human library (Sample3_GSM5676874).

* B2, run 6e5a33230a46 (the parent folder bound): the plan card said species = human, and that one
  value was forced onto every per-library call the model sent as mouse. Every call also named a
  library folder inside the bound folder and was refused with a bare "input path must identify
  exactly one attached dataset or input".
* B2, continued: "Abort the run" on the decision card did not end the run; only Stop did.
* B1, run 1692dc47adc7 (three folders bound): every number was right, and the chat reply was one total
  line, because the three-library result reached the step as a bounded preview without its rows.
"""
from __future__ import annotations

import contextvars
import json
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("yaml")

from fastapi.testclient import TestClient  # noqa: E402

from aiscientist.agents.mcp_analysis import AnalysisAdapter  # noqa: E402
from aiscientist.agents.mcp_bridge import load_servers  # noqa: E402
from aiscientist.agents.plan_doc import PlanDoc, PlanStep, check_adherence  # noqa: E402
from aiscientist.agents.research_harness import HarnessContext, HarnessTool, ResearchHarness  # noqa: E402
from aiscientist.agents.research_lab import ABORT_RUN_OPTION, LabConfig, ResearchLab, per_library_settings  # noqa: E402
from aiscientist.gateway import app as gw_app  # noqa: E402
from aiscientist.gateway.settings import HPCSettings  # noqa: E402
from test_mcp_analysis import analysis_bridge, config, fixture_result  # noqa: E402,F401  (fixture)
from test_research_lab import _dag_always_revise_complete  # noqa: E402

MOUSE = ("Sample1_WT", "Sample2_Ddx41")
HUMAN = ("Sample3_GSM5676874",)
LIBS = MOUSE + HUMAN


@pytest.fixture(autouse=True)
def _clean_conns(monkeypatch):
    monkeypatch.setattr(gw_app, "_AUTH_ENABLED", False)
    yield
    gw_app.CONNECTIONS.clear()


# --- B2: one plan value is not forced onto every library -------------------------------------------

QC_STEP = ("**CellQC quality control** — Run `mcp_run_cellqc` with species human over the bound "
           "libraries, removing cells whose reads are more than 10% mitochondrial.")
# A plan that chooses which libraries to QC: a choice for the whole call, which the plan keeps.
TWO_STEP = ("**CellQC on the mouse libraries** — Run `mcp_run_cellqc` with species mouse on "
            "Sample1_WT and Sample2_Ddx41, removing cells whose reads are more than 10% mitochondrial.")


def _cellqc_catalog(calls: list) -> "list[HarnessTool]":
    def run(args, _ctx):
        calls.append(dict(args))
        return {"status": "ok", "cells_before": 48112, "cells_after": 41526}
    return [HarnessTool("mcp_run_cellqc", "CellQC test double", {"type": "object", "properties": {
        "species": {"type": "string", "default": "auto"}, "max_pct_mt": {"type": "number", "default": 10},
        "samples": {"type": "array", "items": {"type": "string"}}, "dataset": {"type": "string"}}}, run)]


def _complete(step: str, settings: dict):
    def complete(messages):
        system = messages[0]["content"]
        if "Principal Investigator of a bioinformatics lab" in system:
            return json.dumps({"agenda": [step]})
        if "filling in a form" in system:
            return json.dumps([{"step": 1, "settings": settings}])
        if "rigorous scientific Critic" in system:
            return json.dumps({"verdict": "accept", "score": 0.9, "critique": "ok"})
        return "FINAL REPORT"
    return complete


def _qc_lab(calls: list, briefs: list, model_args: dict, libraries, *, step: str = QC_STEP,
            settings: "dict | None" = None, review: bool = False) -> ResearchLab:
    def chat(messages, _tools):
        if any(m.get("role") == "tool" for m in messages):
            return {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
                "name": "finish", "arguments": json.dumps({"answer": "done"})}}]}
        briefs.append(next(m["content"] for m in messages if m.get("role") == "user"))
        return {"content": "", "tool_calls": [{"id": "t", "type": "function", "function": {
            "name": "mcp_run_cellqc", "arguments": json.dumps(model_args)}}]}

    decisions = {"cellranger_layout": {"n_libraries": len(libraries),
                                       "libraries": [{"sample": s} for s in libraries]}}
    return ResearchLab(HarnessContext(decisions=decisions, tunnel_port=1, model="m"),
                       LabConfig(plan_yaml=True, plan_review=review, auto_select_skill=False,
                                 mode="single", planner="linear"),
                       complete_fn=_complete(step, settings if settings is not None
                                             else {"species": "human", "max_pct_mt": 10}),
                       scientist=ResearchHarness(catalog=_cellqc_catalog(calls), chat_fn=chat))


def _of(events, kind):
    return [e for e in events if e["type"] == kind]


def test_cellqc_names_its_per_library_settings():
    assert per_library_settings("mcp_run_cellqc") == ("species", "chemistry")
    assert per_library_settings("run_cellqc") == per_library_settings("mcp_run_cellqc")
    assert per_library_settings("mcp_run_clustering") == ()


@pytest.mark.parametrize("model_args, ran", [
    # One call over every library, species read from each: CellQC QCs each species on its own.
    ({}, {}),
    ({"species": "auto"}, {"species": "auto"}),
    # The mouse libraries, as the model sent them in run 6e5a33230a46.
    ({"species": "mouse", "samples": list(MOUSE)}, {"species": "mouse", "samples": list(MOUSE)}),
])
def test_over_mixed_species_libraries_the_planners_species_is_not_on_the_card_or_the_call(model_args, ran):
    calls: list = []
    events: list = []
    _qc_lab(calls, [], model_args, LIBS).run("Do cellqc quality control", events.append)
    # The card shows what runs: no single species for three libraries of two species.
    steps = _of(events, "plan_doc")[0]["steps"]
    assert steps[0].get("settings") == {"max_pct_mt": 10.0}
    assert {"param": "species", "value": "human", "why": "per_library"}.items() <= \
        _of(events, "plan_bind_dropped")[0]["dropped"][0].items()
    # The plan's species = human ran on none of them; the cohort-wide threshold still did.
    assert calls == [{**ran, "max_pct_mt": 10.0}]
    assert not _of(events, "plan_setting_enforced")
    check = _of(events, "plan_adherence")[0]
    assert check["ok"] is True and "per_call" not in check["steps"][0]


def test_a_species_put_on_the_card_by_hand_is_not_forced_onto_every_library():
    """A hand edit can still set one species over several libraries: it is said, not forced."""
    calls: list = []
    briefs: list = []
    events: list = []
    seen: list = []

    def review(_kind, _payload):
        seen.append(1)
        if len(seen) == 1:
            doc = _of(events, "plan_doc")[-1]["yaml"]
            assert "      max_pct_mt: 10.0\n" in doc
            return {"action": "edit", "plan_yaml": doc.replace("      max_pct_mt: 10.0\n",
                                                               "      max_pct_mt: 10.0\n      species: human\n")}
        return {"action": "approve"}

    lab = _qc_lab(calls, briefs, {"species": "mouse", "samples": list(MOUSE)}, LIBS, review=True)
    lab.run("Do cellqc quality control", events.append, review)
    assert calls == [{"species": "mouse", "samples": list(MOUSE), "max_pct_mt": 10.0}]
    assert not _of(events, "plan_setting_enforced")
    said = _of(events, "plan_setting_per_library")
    assert len(said) == 1 and said[0]["settings"] == {"species": "human"}
    assert said[0]["libraries"] == list(LIBS)
    assert "NOT applied to every call" in briefs[0] and "Sample3_GSM5676874" in briefs[0]
    # The read-back does not call a per-library value a different setting than approved.
    check = _of(events, "plan_adherence")[0]
    assert check["ok"] is True and check["steps"][0]["per_call"] == {"species": "human"}


def test_the_libraries_a_plan_chooses_stay_pinned_over_several_libraries():
    """`samples` chooses which libraries the call QCs: three bound, the plan QCs two, and a call the
    model sends over all three runs over the two (and the read-back compares it)."""
    calls: list = []
    events: list = []
    lab = _qc_lab(calls, [], {"species": "mouse", "samples": list(LIBS)}, LIBS, step=TWO_STEP,
                  settings={"species": "mouse", "samples": list(MOUSE), "max_pct_mt": 10})
    lab.run("Do cellqc quality control on the mouse libraries", events.append)
    assert _of(events, "plan_doc")[0]["steps"][0]["settings"] == {"samples": list(MOUSE), "max_pct_mt": 10.0}
    assert calls == [{"species": "mouse", "samples": list(MOUSE), "max_pct_mt": 10.0}]
    enforced = _of(events, "plan_setting_enforced")
    assert enforced and enforced[0]["overrode"] == [{"param": "samples", "approved": list(MOUSE),
                                                     "model": list(LIBS)}]
    check = _of(events, "plan_adherence")[0]
    assert check["ok"] is True and check["steps"][0]["status"] == "as_planned"


def test_one_library_keeps_the_approved_species():
    calls: list = []
    events: list = []
    _qc_lab(calls, [], {"species": "mouse"}, HUMAN).run("Do cellqc quality control", events.append)
    assert _of(events, "plan_doc")[0]["steps"][0]["settings"] == {"species": "human", "max_pct_mt": 10.0}
    assert calls == [{"species": "human", "max_pct_mt": 10.0}]
    enforced = _of(events, "plan_setting_enforced")
    assert enforced and enforced[0]["overrode"] == [{"param": "species", "approved": "human", "model": "mouse"}]
    assert not _of(events, "plan_setting_per_library")


def test_the_read_back_holds_back_only_the_step_it_is_told_about():
    one = PlanStep(id="s1", text=QC_STEP, tool="mcp_run_cellqc", settings={"species": "human"})
    two = PlanStep(id="s2", text=TWO_STEP, tool="mcp_run_cellqc", settings={"species": "human"})
    doc = PlanDoc(request="qc", steps=(one, two))
    executed = [{"step": s.text, "accepted": True,
                 "calls": [{"tool": "mcp_run_cellqc", "args": {"species": "mouse"}, "ok": True}]}
                for s in (one, two)]
    plain = check_adherence(doc, executed)
    assert [r["status"] for r in plain["steps"]] == ["settings_differ", "settings_differ"]
    held = check_adherence(doc, executed, per_call={"s1": ("species",)})
    assert [r["status"] for r in held["steps"]] == ["as_planned", "settings_differ"]
    assert held["steps"][0]["per_call"] == {"species": "human"} and "per_call" not in held["steps"][1]


def test_a_failed_call_names_the_approved_value_that_ran():
    fed: list = []

    def broken(_args, _ctx):
        raise ValueError("input path must identify exactly one attached dataset or input")

    def chat(messages, _tools):
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            fed.append(tool_msgs[-1]["content"])
            return {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
                "name": "finish", "arguments": json.dumps({"answer": "failed"})}}]}
        return {"content": "", "tool_calls": [{"id": "t", "type": "function", "function": {
            "name": "mcp_run_cellqc", "arguments": json.dumps({"species": "mouse"})}}]}

    tool = HarnessTool("mcp_run_cellqc", "CellQC", {"type": "object", "properties": {
        "species": {"type": "string"}}}, broken)
    ResearchHarness(catalog=[tool], chat_fn=chat).run(
        "QC.", HarnessContext(decisions={}, tunnel_port=1, model="m"),
        pinned_args={"mcp_run_cellqc": {"species": "human"}})
    assert '"approved_settings_applied": {"species": "human"}' in fed[0]
    assert "exactly one attached dataset" in fed[0]


def test_a_library_inside_the_bound_folder_is_refused_with_what_to_send_instead(tmp_path):
    server, = load_servers(config(tmp_path, "cellqc"))
    adapter = AnalysisAdapter(server)
    root = "/hpc/sessions/s1/inputs/CellQC_testdata"
    executor = SimpleNamespace(dataset_path=f"{root}/Sample1_WT/outs/filtered_feature_bc_matrix.h5",
                               dataset_root=root, inputs=[])
    for args in ({"dataset": f"{root}/Sample3_GSM5676874"},
                 {"dataset_paths": [f"{root}/Sample1_WT", f"{root}/Sample2_Ddx41/"]},
                 {"dataset": "$AISCIENTIST_DATASET_ROOT/Sample3_GSM5676874"}):
        with pytest.raises(ValueError) as err:
            adapter.prepare(args, executor, tool="run_cellqc")
        text = str(err.value)
        assert text.startswith("input path must identify exactly one attached dataset or input")
        assert "inside the bound folder CellQC_testdata" in text
        assert "leave `dataset` and `dataset_paths` out" in text and "`samples` chooses libraries" in text
        assert "/hpc/" not in text, "the refusal names folders, never a server path"
    # A path outside the bound data gets the plain refusal; the bound folder itself still binds.
    with pytest.raises(ValueError) as err:
        adapter.prepare({"dataset": "/elsewhere/Sample1_WT"}, executor, tool="run_cellqc")
    assert str(err.value) == "input path must identify exactly one attached dataset or input"
    assert "dataset" not in adapter.prepare({"dataset": root}, executor, tool="run_cellqc").arguments


def test_the_bound_folder_binds_by_its_own_name(tmp_path):
    """Staging run 55cb20a64da6 bound one library folder from the server's data; the model sent
    dataset="Sample2_Ddx41", the name the bind message gave it, and every call was refused."""
    server, = load_servers(config(tmp_path, "cellqc"))
    adapter = AnalysisAdapter(server)
    root = "/hpc/sessions/s1/inputs/data_Users_shared/deployment/Sample2_Ddx41"
    executor = SimpleNamespace(dataset_path=f"{root}/filtered_feature_bc_matrix.h5",
                               dataset_root=root, inputs=[])
    for name in ("Sample2_Ddx41", root):
        call = adapter.prepare({"dataset": name}, executor, tool="run_cellqc")
        assert "dataset" not in call.arguments, "the container reads the bound folder itself"
    with pytest.raises(ValueError) as err:
        adapter.prepare({"dataset": "Sample1_WT"}, executor, tool="run_cellqc")
    assert str(err.value) == "input path must identify exactly one attached dataset or input"


# --- B2, continued: "Abort the run" ends the run as Stop does ---------------------------------------

def _conn():
    conn = gw_app.Connection(HPCSettings(), mock=True, loop=__import__("asyncio").new_event_loop(),
                             username="tester")
    conn.status = "ready"
    conn.executor = object()
    conn.alloc = object()
    conn.push = lambda *_a, **_k: None
    gw_app.CONNECTIONS[conn.id] = conn
    return conn


def _start(conn, conversation_id, run_id):
    ctx = contextvars.copy_context()

    def begin():
        run = conn.begin_run(conversation_id)
        conn.bind_run_id(run, run_id)
        run.running = True
        return run
    return ctx.run(begin), ctx


def _abort(conn, conversation_id):
    return TestClient(gw_app.app).post("/api/lab/plan", json={
        "connection_id": conn.id, "conversation_id": conversation_id, "action": "revise",
        "feedback": ABORT_RUN_OPTION}).json()


def test_abort_at_a_waiting_failure_fork_ends_the_run():
    """The decision card of a failed step is up and the run waits for it: Abort answers it, and the
    run stops as Stop would stop it, with what it finished."""
    conn = _conn()
    run, ctx = _start(conn, "conv-B2", "6e5a33230a46")
    other, _ = _start(conn, "conv-other", "other-run")
    refused = "input path must identify exactly one attached dataset or input"

    def chat(messages, _tools):
        # B2's step: each call is refused, then the step gives up and the Critic sends it back.
        if any(m.get("role") == "tool" for m in messages):
            return {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
                "name": "finish", "arguments": json.dumps({"answer": "every call was refused"})}}]}
        return {"content": "", "tool_calls": [{"id": "t", "type": "function", "function": {
            "name": "mcp_run_cellqc", "arguments": json.dumps({"dataset": "Sample1_WT"})}}]}

    cellqc = HarnessTool("mcp_run_cellqc", "CellQC", {"type": "object", "properties": {
        "dataset": {"type": "string"}}}, lambda a, c: {"status": "error", "error": refused})
    lab = ResearchLab(HarnessContext(decisions={}, tunnel_port=1, model="m"),
                      LabConfig(planner="dag", auto_select_skill=False, max_revisions=0),
                      complete_fn=_dag_always_revise_complete(
                          ["**CellQC quality control** — Run `mcp_run_cellqc` on the bound libraries."]),
                      scientist=ResearchHarness(catalog=[cellqc], chat_fn=chat))
    events: list = []
    out: dict = {}

    def go():
        out["result"] = lab.run("Do cellqc quality control", on_event=events.append,
                                should_cancel=run.chat_stop.is_set,
                                decision_review=lambda fork: gw_app._decision_review(
                                    conn, lambda *_a, **_k: None, fork, timeout=30))

    worker = threading.Thread(target=ctx.run, args=(go,))
    worker.start()
    for _ in range(2000):
        if run.pending_plan is not None:
            break
        time.sleep(0.005)
    assert run.pending_plan["kind"] == "decision"
    assert ABORT_RUN_OPTION in run.pending_plan["payload"]["options"]
    assert _abort(conn, "conv-B2") == {"status": "stopping", "action": "abort"}
    worker.join(timeout=30)
    assert not worker.is_alive(), "the run ended instead of waiting out the decision timeout"
    assert run.chat_stop.is_set() and not run.hard_stop.is_set()
    assert any(e["type"] == "run_cancelled" for e in events)
    assert out["result"].converged is False
    assert not other.chat_stop.is_set(), "another chat's run is not touched"


def test_abort_from_a_card_the_run_no_longer_waits_for_still_ends_the_run():
    """Run 6e5a33230a46: the first decision had timed out and the run was running tool calls when
    "Abort the run" was clicked. The answer used to be nobody's; now it stops the run."""
    conn = _conn()
    run, _ctx = _start(conn, "conv-B2", "6e5a33230a46")
    assert run.pending_plan is None
    assert _abort(conn, "conv-B2") == {"status": "stopping", "action": "abort"}
    assert run.chat_stop.is_set() and not run.hard_stop.is_set()
    # A second Abort on a run already stopping is not a second Stop: the write-up still runs.
    assert _abort(conn, "conv-B2")["status"] == "stopping"
    assert not run.hard_stop.is_set()


def test_a_timed_out_decision_closes_only_its_own_chats_card():
    """Two chats on one connection: B's plan card waits while A's decision times out. The close
    goes to A's chat, and B's plan is still waiting."""
    conn = _conn()
    pushed: list = []
    conn.push = lambda payload, **_k: pushed.append(payload)
    a, ctx_a = _start(conn, "conv-A", "runA")
    b, _ = _start(conn, "conv-B", "runB")
    b.pending_plan = {"kind": "agenda", "payload": ["CellQC quality control"]}
    node = SimpleNamespace(id="s1-failfork", goal="Step failed after 1 attempts",
                           options=("Skip this step", ABORT_RUN_OPTION))
    out = ctx_a.run(gw_app._decision_review, conn, lambda *_a, **_k: None, node, timeout=0.05)
    assert out == {"action": "proceed", "timed_out": True}
    assert [(p["type"], p.get("conversation_id")) for p in pushed] == [
        ("decision_prompt", "conv-A"), ("plan_done", "conv-A")]
    assert a.pending_plan is None and b.pending_plan == {"kind": "agenda", "payload": ["CellQC quality control"]}


def test_abort_is_not_read_into_a_plan_card():
    conn = _conn()
    run, _ctx = _start(conn, "conv-B2", "6e5a33230a46")
    run.pending_plan = {"kind": "agenda", "payload": ["CellQC quality control"]}
    reply = _abort(conn, "conv-B2")
    assert reply == {"status": "ok", "action": "revise"}
    assert not run.chat_stop.is_set()
    assert run.plan_value["feedback"] == ABORT_RUN_OPTION


# --- B1: the reply to a multi-sample run has a row and the warnings of each sample -----------------

def _library(sample, species, cr, filt, kept, *, mito, ambient, kappa, removed):
    """One library of CellQC's result, with the many metrics the real one carries."""
    row = {"sample": sample, "species": species, "cells_cellranger": cr, "cells_after_filter": filt,
           "cells_after_doublets": kept, "frac_retained": round(kept / cr, 4),
           "doublets_removed": filt - kept, "doublet_kappa": kappa, "median_pct_mt": mito,
           "median_pct_mt_kept": round(mito * 0.9, 4), "ambient_soupx_contamination_mean": ambient,
           "ambient_decontx_contamination_mean": ambient * 2, "removed_only_by": removed,
           "removed_by_mito_total": removed["max_pct_mt"] + removed["several_thresholds"],
           "n_mt_genes": 13, "mt_matched_by": "prefix"}
    row.update({f"metric_{i}": i * 1.5 for i in range(40)})
    return row


_WARNINGS = [
    "Sample1_WT: the two doublet callers agree poorly (kappa 0.07), so the choice of decider drives "
    "which cells are removed.",
    "Sample2_Ddx41: the two doublet callers agree poorly (kappa 0.14), so the choice of decider drives "
    "which cells are removed.",
    "Sample2_Ddx41: barcode-rank knee (117 UMIs) is below the inflection (683 UMIs); the knee diagnostic "
    "is inconsistent. Cell Ranger's called cells were used.",
    "Sample3_GSM5676874: max_pct_mt=10.0% alone removed 2,277 of 13,559 cells (16.8%); median before "
    "filtering: 6.09%. Check that threshold against this tissue before using the result.",
]


def _b1_result():
    libs = [
        _library("Sample1_WT", "mouse", 18681, 18011, 16750, mito=0.75, ambient=0.025, kappa=0.07,
                 removed={"min_counts": 4, "min_features": 27, "max_pct_mt": 541, "several_thresholds": 98}),
        _library("Sample2_Ddx41", "mouse", 15872, 15482, 14553, mito=0.77, ambient=0.016, kappa=0.14,
                 removed={"min_counts": 2, "min_features": 28, "max_pct_mt": 317, "several_thresholds": 43}),
        _library("Sample3_GSM5676874", "human", 13559, 11234, 10223, mito=6.09, ambient=0.010, kappa=0.71,
                 removed={"min_counts": 0, "min_features": 16, "max_pct_mt": 2277, "several_thresholds": 32}),
    ]
    return {"step": "qc", "method": "CellQC 0.3.6", "libraries": libs, "n_libraries": 3,
            "excluded_libraries": [], "cells_before": 48112, "cells_after": 41526, "genes_after": 33696,
            "pct_cells_removed": 13.69, "thresholds": {"min_counts": 500, "min_features": 300, "max_pct_mt": 10.0},
            "threshold_defaults": {"min_counts": 500, "min_features": 300, "max_pct_mt": 10.0},
            "ambient": {"applied": "soupx", "compared": "decontx"},
            "doublets": {"decider": "doubletfinder", "callers": ["doubletfinder", "scdblfinder"]},
            "warnings": list(_WARNINGS),
            "notes": ["The libraries are from different species (mouse: Sample1_WT, Sample2_Ddx41; human: "
                      "Sample3_GSM5676874). Each species was QC'd separately with its own gene sets and "
                      "merged into its own result dataset."],
            "checkpoints": {"mouse": {"checkpoint": "adata_qc.h5ad", "cells": 31303},
                            "human": {"checkpoint": "adata_qc.human.h5ad", "cells": 10223}},
            "assumptions": {"species": ["mouse+human", "mouse for Sample1_WT, Sample2_Ddx41 (read from "
                                        "Cell Ranger output); human for Sample3_GSM5676874"],
                            "chemistry": ["next_gem+next_gem", "next_gem for both species' libraries"]}}


def _qc_run(response):
    return SimpleNamespace(rounds=[{"step": "**CellQC on all three libraries** — `mcp_run_cellqc`.",
                                    "specialist": "QC", "verdict": {"verdict": "accept"},
                                    "scientist_result": {"steps": [{"tool": "mcp_run_cellqc", "ok": True,
                                                                    "result": response}]}}],
                           skipped_steps=[])


def test_a_three_library_reply_has_a_row_and_the_warnings_of_each_sample(analysis_bridge):  # noqa: F811
    runner, ctx, make = analysis_bridge
    value, output = fixture_result(runner)
    (output / "work" / "adata_qc.human.h5ad").write_bytes(b"human checkpoint bytes")
    value.update(_b1_result())
    runner.fixture.write_text(json.dumps(value))
    response = make().executor({}, ctx)
    # What the step holds is the bounded preview: totals, and not every library's row (run 1692dc47adc7).
    assert response["status"] == "ok", {k: response.get(k) for k in ("error", "stderr", "returncode")}
    assert response["cells_before"] == 48112
    assert len(response.get("libraries") or []) < 3, "the precondition of the defect"
    art = runner.artifacts

    reply = gw_app._qc_chat_reply(art, _qc_run(response))
    assert "`run_cellqc` on Sample1_WT, Sample2_Ddx41, Sample3_GSM5676874." in reply
    assert "**41,526 of 48,112 cells kept (86.3%)**" in reply
    assert "| Library | Species | Cell Ranger cells |" in reply and "| ambient RNA |" in reply
    assert "| Sample1_WT | mouse | 18,681 | 18,011 | 16,750 | 1,261 | 89.7% |" in reply
    assert "| Sample2_Ddx41 | mouse | 15,872 | 15,482 | 14,553 | 929 | 91.7% |" in reply
    assert "| Sample3_GSM5676874 | human | 13,559 | 11,234 | 10,223 | 1,011 | 75.4% |" in reply
    assert "| 2.5% |" in reply and "| 1.0% |" in reply
    assert ("- Sample3_GSM5676874 — filters removed 2,325: 2,277 only for mitochondrial RNA above 10%, "
            "16 only for fewer than 300 genes, 32 for more than one.") in reply
    # Each sample's warnings, in the order of the table.
    for needle in ("Sample1_WT: Doublet filtering needs review", "Sample2_Ddx41: barcode-rank knee (117 UMIs)",
                   "Sample3_GSM5676874: max_pct_mt=10.0% alone removed 2,277 of 13,559 cells (16.8%)"):
        assert needle in reply
    assert reply.index("Sample1_WT: Doublet") < reply.index("Sample2_Ddx41: barcode") < reply.index(
        "Sample3_GSM5676874: max_pct_mt")
    assert "Each species was QC'd separately" in reply

    shown = gw_app._default_qc_display(reply, art, _qc_run(response))
    for needle in ("| Sample3_GSM5676874 | human | 13,559 |", "Sample3_GSM5676874: max_pct_mt=10.0% alone removed",
                   "Sample2_Ddx41: barcode-rank knee"):
        assert needle in shown


def test_a_full_result_of_another_call_is_not_read(tmp_path):
    full = _b1_result()
    rel = "mcp/cellqc/default/tasks/task-one/run_cellqc.json"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text(json.dumps({**full, "cells_before": 99999}))
    preview = {"status": "ok", "cells_before": 48112, "cells_after": 41526, "n_libraries": 3,
               "full_result": rel, "response_compacted": True}
    assert gw_app._qc_complete_result(tmp_path, preview) is preview
    (tmp_path / rel).write_text(json.dumps(full))
    assert len(gw_app._qc_complete_result(tmp_path, preview)["libraries"]) == 3
    # A path out of the run's folder is never read.
    assert gw_app._qc_complete_result(tmp_path, {**preview, "full_result": "mcp/../../x.json"})["full_result"]
    assert "libraries" not in gw_app._qc_complete_result(tmp_path, {**preview, "full_result": "mcp/../../x.json"})


def test_the_chat_says_the_plans_species_was_not_applied_to_every_library():
    said = gw_app._lab_event_to_chat({"type": "plan_setting_per_library", "tool": "mcp_run_cellqc",
                                      "settings": {"species": "human"}, "libraries": list(LIBS)})
    text = " ".join(str(m) for m in said)
    assert "species = 'human' from the plan is one value for 3 libraries" in text
    assert "not applied to every call" in text


# --- B1 on v0.4.26rc5, staging run b0176a51aa7d: the libraries split into one call per species ------
#
# The plan's one step said the libraries "are split by species and QC'd in separate CellQC runs ...
# the mouse libraries together, and the human library on its own". The scientist sent one
# run_cellqc call per species. A run_cellqc call ends its step's attempt, so each attempt held one
# species: mouse (cellqc_mouse), then human (human_grch38), then mouse again (default). The Critic
# sent each back for the libraries it left out, the step failed after three attempts, the reply
# called the human library "bound but not QC'd", and the dataset named after all three libraries held
# the 31,303 mouse cells only: each call replaces the previous call's checkpoint.

STAGING_STEP = ("**CellQC quality control** — Run `mcp_run_cellqc` on the three bound libraries. They "
                "are split by species and QC'd in separate CellQC runs: the mouse libraries together, "
                "and the human library on its own.")
STAGING_RUN = "b0176a51aa7d"


def _staging_lab(calls: list, briefs: list, critiques: list, planner: str) -> ResearchLab:
    def cellqc(args, _ctx):
        calls.append(dict(args))
        qcd = list(args.get("samples") or LIBS)
        return {"status": "ok", "cells_before": 100 * len(qcd), "cells_after": 90 * len(qcd),
                "libraries_qcd": qcd}

    tool = HarnessTool("mcp_run_cellqc", "CellQC test double", {"type": "object", "properties": {
        "analysis_id": {"type": "string"}, "species": {"type": "string", "default": "auto"},
        "max_pct_mt": {"type": "number", "default": 10},
        "samples": {"type": "array", "items": {"type": "string"}}}}, cellqc)

    def chat(messages, _tools):
        # The staging model: a call per species, then a call for what the Critic said was missing.
        if any(m.get("role") == "tool" for m in messages):
            return {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
                "name": "finish", "arguments": json.dumps({"answer": "done"})}}]}
        brief = next(m["content"] for m in messages if m.get("role") == "user")
        briefs.append(brief)
        if len(briefs) == 1:
            args = {"analysis_id": "cellqc_mouse", "samples": list(MOUSE), "species": "mouse"}
        elif "Do not add a call for Sample3_GSM5676874 alone" in brief:
            args = {}
        else:
            args = {"analysis_id": "human_grch38", "samples": list(HUMAN), "species": "human"}
        return {"content": "", "tool_calls": [{"id": "t", "type": "function", "function": {
            "name": "mcp_run_cellqc", "arguments": json.dumps(args)}}]}

    def complete(messages):
        system = messages[0]["content"]
        if "dependency DAG" in system:
            return json.dumps([{"id": "s1", "depends_on": []}])
        if "alternative ways to accomplish" in system:
            return "[]"
        if "Principal Investigator of a bioinformatics lab" in system:
            return json.dumps({"agenda": [STAGING_STEP]})
        if "filling in a form" in system:
            return json.dumps([{"step": 1, "settings": {}}])
        if "rigorous scientific Critic" in system:
            # The staging Critic: each attempt judged on its own, against all three libraries.
            payload = json.loads(messages[1]["content"])
            qcd = {s for t in payload["tool_results"] for s in (t.get("result") or {}).get("libraries_qcd") or []}
            missing = [s for s in LIBS if s not in qcd]
            if missing:
                critique = (f"The step goal was not met: it required all three libraries, and "
                            f"{', '.join(missing)} is absent from the output.")
                critiques.append(critique)
                return json.dumps({"verdict": "revise", "score": 0.4, "critique": critique})
            return json.dumps({"verdict": "accept", "score": 0.9, "critique": "all three libraries QC'd"})
        return "FINAL REPORT"

    decisions = {"cellranger_layout": {"n_libraries": 3, "datasets": list(LIBS),
                                       "libraries": [{"sample": s} for s in LIBS]}}
    return ResearchLab(HarnessContext(decisions=decisions, tunnel_port=1, model="m"),
                       LabConfig(plan_yaml=True, plan_review=False, auto_select_skill=False,
                                 mode="single", planner=planner),
                       complete_fn=complete, scientist=ResearchHarness(catalog=[tool], chat_fn=chat))


@pytest.mark.parametrize("planner", ["linear", "dag"])
def test_a_step_split_by_species_is_retried_as_one_call_over_every_library(planner):
    calls: list = []
    briefs: list = []
    critiques: list = []
    events: list = []
    result = _staging_lab(calls, briefs, critiques, planner).run(
        "Do cellqc quality controll and give me a result.", events.append)
    # Every attempt is told: one call over all three libraries, not one per species.
    assert "ONE `mcp_run_cellqc` call QCs all of them, each species on its own" in briefs[0]
    assert "Do not split the libraries into one call per species" in briefs[0]
    assert "Your previous attempt" not in briefs[0]
    # The first attempt split them anyway; the retry is told what it left out, and not to add a call
    # for the human library alone (which replaced the mouse result on staging).
    assert ("Your previous attempt's call QC'd only Sample1_WT, Sample2_Ddx41. Do not add a call for "
            "Sample3_GSM5676874 alone") in briefs[1]
    assert calls == [{"analysis_id": "cellqc_mouse", "samples": list(MOUSE), "species": "mouse"}, {}]
    assert critiques == ["The step goal was not met: it required all three libraries, and "
                         "Sample3_GSM5676874 is absent from the output."]
    assert [e["verdict"] for e in _of(events, "critic")] == ["revise", "accept"]
    assert result.accepted_steps == 1 and not _of(events, "step_failure")


def test_a_plan_that_chooses_the_libraries_gets_no_one_call_note():
    """`samples` pinned by the plan: every call QCs exactly those, so there is nothing to split."""
    briefs: list = []
    lab = _qc_lab([], briefs, {"species": "mouse"}, LIBS, step=TWO_STEP,
                  settings={"species": "mouse", "samples": list(MOUSE), "max_pct_mt": 10})
    lab.run("Do cellqc quality control on the mouse libraries", lambda _e: None)
    assert "call QCs all of them" not in briefs[0]


def test_one_library_gets_no_one_call_note():
    briefs: list = []
    _qc_lab([], briefs, {}, HUMAN).run("Do cellqc quality control", lambda _e: None)
    assert "call QCs all of them" not in briefs[0]


def test_the_planner_is_told_one_cellqc_call_not_one_per_species():
    from aiscientist.tools._lib.cellranger import cellranger_layout_hint
    lib = {"bam": True, "raw": ["h5"], "filtered": ["h5"]}
    # Three folders bound (B1), or one folder holding three libraries (B2): the same rule.
    for datasets in (list(LIBS), ["CellQC_testdata"]):
        hint = cellranger_layout_hint({"n_libraries": 3, "datasets": datasets, "all_have_bam": True,
                                       "libraries": [{**lib, "sample": s} for s in LIBS]})
        assert "plan ONE `run_cellqc` over every library (not one per folder or per species" in hint
        assert "QCs each species on its own" in hint
    one = cellranger_layout_hint({"n_libraries": 1, "datasets": ["Sample3_GSM5676874"], "all_have_bam": True,
                                  "libraries": [{**lib, "sample": "Sample3_GSM5676874"}]})
    assert "plan ONE" not in one


def _staging_rounds():
    """The three attempts of staging run b0176a51aa7d, as the run recorded them."""
    mouse = [_library("Sample1_WT", "mouse", 18681, 18011, 16750, mito=0.75, ambient=0.025, kappa=0.3,
                      removed={"min_counts": 4, "min_features": 27, "max_pct_mt": 541, "several_thresholds": 98}),
             _library("Sample2_Ddx41", "mouse", 15872, 15482, 14553, mito=0.77, ambient=0.016, kappa=0.3,
                      removed={"min_counts": 2, "min_features": 28, "max_pct_mt": 317, "several_thresholds": 43})]
    human = [_library("Sample3_GSM5676874", "human", 13559, 11234, 10223, mito=6.09, ambient=0.010, kappa=0.71,
                      removed={"min_counts": 0, "min_features": 16, "max_pct_mt": 2277, "several_thresholds": 32})]
    th = {"min_counts": 500, "min_features": 300, "max_pct_mt": 10.0}

    def call(analysis, libs, args):
        before = sum(lib["cells_cellranger"] for lib in libs)
        after = sum(lib["cells_after_doublets"] for lib in libs)
        return {"tool": "mcp_run_cellqc", "ok": True, "args": args, "result": {
            "status": "ok", "analysis_id": analysis, "libraries": libs, "n_libraries": len(libs),
            "cells_before": before, "cells_after": after, "thresholds": th, "threshold_defaults": th,
            "warnings": [], "notes": []}}

    critique = ("The run produced a usable QC result for the two mouse libraries, but the step goal was "
                "not met: it required all three libraries, and Sample3_GSM5676874 (human, GRCh38) is "
                "absent from the output.")
    attempts = [call("cellqc_mouse", mouse, {"analysis_id": "cellqc_mouse", "samples": list(MOUSE)}),
                call("human_grch38", human, {"analysis_id": "human_grch38", "samples": list(HUMAN)}),
                call("default", mouse, {"samples": list(MOUSE)})]
    return [{"step": STAGING_STEP, "specialist": "QC", "verdict": {"verdict": "revise", "critique": critique},
             "scientist_result": {"steps": [step]}} for step in attempts]


def _bound_three(art):
    (art / "data").mkdir(parents=True, exist_ok=True)
    (art / "data" / "dataset_results.json").write_text(json.dumps({"cellranger_layout": {
        "n_libraries": 3, "datasets": list(LIBS), "libraries": [{"sample": s} for s in LIBS]}}))


def test_a_library_qcd_by_another_attempt_is_not_called_bound_but_not_qcd(tmp_path):
    art = tmp_path / "artifacts"
    _bound_three(art)
    run = SimpleNamespace(rounds=_staging_rounds(), skipped_steps=[])
    reply = gw_app._qc_chat_reply(art, run)
    assert reply.startswith("**Quality control not accepted** — `run_cellqc` on Sample1_WT, Sample2_Ddx41.")
    assert "the numbers below are the last attempt's" in reply
    assert "| Sample1_WT | 18,681 |" in reply and "| Sample2_Ddx41 | 15,872 |" in reply
    assert "Bound but not QC'd" not in reply
    assert ("- **QC'd by another attempt of this step, not in this result:** Sample3_GSM5676874 — "
            "13,559 → 10,223 cells (CellQC analysis `human_grch38`).") in reply
    brief = "\n".join(gw_app._brief_qc_lines(gw_app._qc_step_outcome(run), art))
    assert "Bound but not QC'd" not in brief
    assert "**QC'd by another attempt of this step, not in this result:** Sample3_GSM5676874 — 13,559" in brief
    # A library no call QC'd is still said to be so.
    run.rounds = run.rounds[2:]
    reply = gw_app._qc_chat_reply(art, run)
    assert "- **Bound but not QC'd:** Sample3_GSM5676874." in reply and "another attempt" not in reply


def _checkpoint(work, name, species, libraries, n=4):
    ad = pytest.importorskip("anndata")
    np = pytest.importorskip("numpy")
    data = ad.AnnData(np.ones((n, 6), dtype=np.float32))
    data.obs_names = [f"{species}_{i}" for i in range(n)]
    data.layers["counts"] = data.X.copy()
    data.uns["cellqc"] = {"species": species, "libraries": list(libraries)}
    work.mkdir(parents=True, exist_ok=True)
    data.write_h5ad(work / name)


STAGING_NAME = f"{'_'.join(LIBS)}.processed.20261130-1015.{STAGING_RUN}.h5ad"


def test_a_dataset_is_never_named_after_a_library_it_does_not_hold(tmp_path):
    from aiscientist.tools._lib.result_dataset import export

    _checkpoint(tmp_path / "work", "adata_qc.h5ad", "mouse", MOUSE)       # the last call: mouse only
    out = export(tmp_path, STAGING_NAME, {"run_id": STAGING_RUN, "bound_libraries": list(LIBS),
                                          "library_names": {}})
    assert out["status"] == "ok"
    rd = out["result_dataset"]
    assert rd["name"] == f"Sample1_WT_Sample2_Ddx41.mouse.processed.20261130-1015.{STAGING_RUN}.h5ad"
    assert rd["libraries"] == list(MOUSE) and rd["species"] == "mouse"
    assert rd["libraries_left_out"] == ["Sample3_GSM5676874"]
    assert "bound_libraries" not in rd and "library_names" not in rd
    assert json.loads((tmp_path / "artifacts/data/result_dataset.json").read_text())["name"] == rd["name"]


@pytest.mark.parametrize("held, names", [
    (LIBS, {}),                                                     # one species, all three libraries
    (("original", "original_2", "original_3"),                       # uploads, named by their directory
     {"original": LIBS[0], "original_2": LIBS[1], "original_3": LIBS[2]}),
])
def test_a_dataset_that_holds_every_bound_library_keeps_its_name(tmp_path, held, names):
    from aiscientist.tools._lib.result_dataset import export

    _checkpoint(tmp_path / "work", "adata_qc.h5ad", "mouse", held)
    out = export(tmp_path, STAGING_NAME, {"run_id": STAGING_RUN, "bound_libraries": list(LIBS),
                                          "library_names": names})
    assert out["result_dataset"]["name"] == STAGING_NAME
    assert "libraries_left_out" not in out["result_dataset"]


def test_each_species_dataset_is_named_by_the_runs_names_for_its_libraries(tmp_path):
    from aiscientist.tools._lib.result_dataset import export

    _checkpoint(tmp_path / "work", "adata_qc.h5ad", "mouse", ("original", "original_2"))
    _checkpoint(tmp_path / "work", "adata_qc.human.h5ad", "human", ("original_3",))
    out = export(tmp_path, STAGING_NAME, {"run_id": STAGING_RUN, "bound_libraries": list(LIBS),
                                          "library_names": {"original": LIBS[0], "original_2": LIBS[1],
                                                            "original_3": LIBS[2]}})
    mouse, human = out["result_datasets"]
    assert mouse["name"] == f"Sample1_WT_Sample2_Ddx41.mouse.processed.20261130-1015.{STAGING_RUN}.h5ad"
    assert human["name"] == f"Sample3_GSM5676874.human.processed.20261130-1015.{STAGING_RUN}.h5ad"
    assert human["libraries"] == ["Sample3_GSM5676874"]


def test_the_gateway_tells_the_exporter_which_libraries_were_bound(tmp_path):
    import asyncio
    from aiscientist.tools._lib.result_dataset import export

    _checkpoint(tmp_path / STAGING_RUN / "work", "adata_qc.h5ad", "mouse", MOUSE)
    sent: list = []

    class Executor:                                       # the HPC3 export job, run in place
        should_cancel = None

        def wrote_checkpoint(self):
            return True

        def run_tool(self, name, args, ctx):
            sent.append(args["meta"])
            return export(ctx.workspace, args["name"], args["meta"])

    conn = SimpleNamespace(settings=SimpleNamespace(temp_ttl_days=3, checkpoint_ttl_days=7, session_cleanup=True),
                           workspace=tmp_path, owner="u")
    layout = {"n_libraries": 3, "datasets": list(LIBS), "libraries": [{"sample": s} for s in LIBS]}
    said: list = []
    rd = asyncio.run(gw_app._export_result_dataset(
        conn, STAGING_RUN, {"input_name": "_".join(LIBS), "cellranger_layout": layout}, Executor(), "q",
        lambda *a, **k: said.append(a)))
    assert sent[0]["bound_libraries"] == list(LIBS) and sent[0]["library_names"] == {}
    assert rd["name"].startswith("Sample1_WT_Sample2_Ddx41.mouse.processed.")
    assert any("Sample1_WT_Sample2_Ddx41.mouse.processed." in str(a) for a in said)
    assert not any("Sample3_GSM5676874" in str(a) for a in said)


def test_the_bound_libraries_are_named_as_the_run_names_them():
    layout = {"libraries": [{"sample": "Ddx41_sample2", "dir": "/d/datasets/u1/original", "rel": "."},
                            {"sample": "Sample1_WT", "dir": "/d/in/Sample1_WT", "rel": "."}]}
    assert gw_app._bound_library_names(layout) == (["Ddx41_sample2", "Sample1_WT"], {"original": "Ddx41_sample2"})
    assert gw_app._bound_library_names(None) == ([], {})


def test_cellqcs_result_directory_is_named_after_the_libraries_it_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(gw_app, "CONSOLE_RUNS_DIR", tmp_path)
    conn = SimpleNamespace(owner="yijus12", settings=SimpleNamespace(
        temp_ttl_days=3, checkpoint_ttl_days=7, session_cleanup=True))
    layout = {"n_libraries": 3, "datasets": list(LIBS), "libraries": [{"sample": s} for s in LIBS]}
    decisions = {"input_name": "_".join(LIBS), "cellranger_layout": layout}
    pointer = gw_app._result_pointer_path("yijus12", STAGING_RUN, "cellqc")
    pointer.parent.mkdir(parents=True)
    for held, stem in ((MOUSE, "Sample1_WT_Sample2_Ddx41"), (LIBS, "_".join(LIBS))):
        pointer.write_text(json.dumps({"path": "/hpc/result/cellqc", "libraries": list(held),
                                       "files": [{"name": "report.html", "size": 9}], "size_bytes": 9}))
        rec = gw_app._stamp_cellqc_result(conn, STAGING_RUN, decisions, True, lambda *a: None)
        assert rec["name"].startswith(f"{stem}.cellqc.") and rec["name"].endswith(f".{STAGING_RUN}")
        assert rec.get("libraries_left_out", []) == [lib for lib in LIBS if lib not in held]
