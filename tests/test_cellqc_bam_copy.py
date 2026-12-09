"""A Cell Ranger delivery's BAM is copied to HPC3 only when the request needs the reads.

RCHENLAB/AiScientist issue 179: a run that bound Sample2_Ddx41 from the server copied its 16.8 GB to
the session on HPC3, 15.6 GB of it the BAM, which only CellQC's nuclear-fraction step reads. CellQC
skips that step when the BAM (with its .bai) is absent, without a word. Yijun's choice (2026-12-08):
hold the BAM back unless the user's own words ask for the nuclear fraction or read-level analysis,
and say so in the run's log, the planner's notes, the bind preview and the QC reply."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from aiscientist.gateway import server_data as sd
from aiscientist.tools.api import (
    cellranger_layout_hint, describe_cellranger_layout, merge_cellranger_layouts)

BAM = "possorted_genome_bam.bam"


@pytest.fixture
def delivery(tmp_path, monkeypatch):
    """An allowlisted root with two Cell Ranger libraries, and a folder of BAMs that is not one."""
    root = (tmp_path / "shared").resolve()
    for sample, bam in (("Sample1_WT", 1000), ("Sample2_Ddx41", 2000)):
        outs = root / "lab" / sample / "outs"
        outs.mkdir(parents=True)
        for name, size in {"filtered_feature_bc_matrix.h5": 30, "raw_feature_bc_matrix.h5": 90,
                           "metrics_summary.csv": 2, BAM: bam, f"{BAM}.bai": 10}.items():
            (outs / name).write_bytes(b"x" * size)
    aligned = root / "lab" / "aligned"
    aligned.mkdir()
    for name, size in {"tumor.bam": 500, "tumor.bam.bai": 5, "normal.cram": 400,
                       "normal.cram.crai": 4}.items():
        (aligned / name).write_bytes(b"y" * size)
    monkeypatch.setenv(sd.ROOTS_ENV, str(root))
    return root


def _scan(root: Path, rel: str, **kw) -> sd.Scan:
    return sd.scan(root / rel, root, sd.server_data_roots(), describe_cellranger_layout, **kw)


# --- which requests need the reads ------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Run CellQC including the nuclear fraction",
    "QC with nuclear-fraction plots", "show nuclear_fraction per cell", "DropletQC please",
    "look at the BAM", "看一下BAM文件里的reads", "count intronic reads", "exon 7 deletion of Ddx41",
    "RNA velocity with scVelo", "spliced vs unspliced counts", "read coverage over Ddx41",
    "make an IGV snapshot", "allele-specific expression", "call SNVs",
    "variant calling on the reads", "计算细胞核比例", "看看内含子的比例", "做RNA速度分析",
])
def test_a_request_that_needs_the_reads_is_recognised(text):
    assert sd.wants_reads(text)


@pytest.mark.parametrize("text", [
    "Do CellQC quality control on Sample2_Ddx41.",
    "QC these libraries and remove doublets", "cluster and annotate the cells",
    "Compare Ddx41 mutant and wild-type expression", "What does the ambient RNA look like?",
    "differential expression between the two genotypes", "compare a parallel batch",
    "做质控并去除双细胞", "", None,
])
def test_an_ordinary_qc_request_does_not(text):
    assert not sd.wants_reads(text)


def test_the_plan_reply_counts_as_the_users_words():
    assert sd.wants_reads("Do CellQC on Sample2_Ddx41.", "please include the nuclear fraction")


# --- what is copied ---------------------------------------------------------------------------


def test_a_cell_ranger_delivery_holds_its_bams_back_unless_asked(delivery):
    found = _scan(delivery, "lab")
    assert sorted(found.held) == [(f"Sample1_WT/outs/{BAM}", 1000), (f"Sample1_WT/outs/{BAM}.bai", 10),
                                  (f"Sample2_Ddx41/outs/{BAM}", 2000),
                                  (f"Sample2_Ddx41/outs/{BAM}.bai", 10)]
    copied = {rel for rel, _ in found.copy}
    assert "Sample2_Ddx41/outs/filtered_feature_bc_matrix.h5" in copied
    # The aligned/ folder beside the libraries is not a library: its BAMs may be the data.
    assert {rel for rel in copied if sd.is_read_alignment(rel)} == {
        "aligned/tumor.bam", "aligned/tumor.bam.bai", "aligned/normal.cram", "aligned/normal.cram.crai"}
    asked = _scan(delivery, "lab", include_reads=True)
    assert asked.held == [] and asked.copy_bytes == found.copy_bytes + found.held_bytes


def test_a_folder_that_is_not_a_cell_ranger_delivery_is_copied_whole(delivery):
    """There the BAMs may be the data itself."""
    found = _scan(delivery, "lab/aligned")
    assert found.cellranger is None and found.held == []
    assert {rel for rel, _ in found.copy} == {"tumor.bam", "tumor.bam.bai", "normal.cram",
                                              "normal.cram.crai"}


def test_a_bam_an_earlier_run_copied_stays_and_is_reported(delivery):
    from tests.test_server_data import _FakeHPC
    hpc = _FakeHPC()
    first = sd.sync_to_hpc(hpc, _scan(delivery, "lab/Sample2_Ddx41", include_reads=True), "/dfs/m")
    assert f"/dfs/m/outs/{BAM}" in hpc.files and first["held_there"] == []
    hpc.puts.clear()
    again = sd.sync_to_hpc(hpc, _scan(delivery, "lab/Sample2_Ddx41"), "/dfs/m")
    assert hpc.puts == [] and again["held_there"] == [f"outs/{BAM}", f"outs/{BAM}.bai"]
    # Half a BAM (an interrupted copy) is not there: CellQC would need the whole file.
    hpc.files[f"/dfs/m/outs/{BAM}"] = 12
    assert sd.sync_to_hpc(hpc, _scan(delivery, "lab/Sample2_Ddx41"), "/dfs/m")["held_there"] \
        == [f"outs/{BAM}.bai"]


# --- the gateway: the copy, the recorded delivery, the planner's hint ---------------------------

pytest.importorskip("fastapi")
from aiscientist.gateway import app as gw_app  # noqa: E402


def _conn(tmp_path):
    from tests.test_server_data import _conn as make
    return make(tmp_path, analysis_on_hpc=True)


def _admit(conn, paths, include_reads=False):
    said: list[str] = []
    bound = [{"path": p, "name": p.rsplit("/", 1)[-1], "role": None} for p in paths]
    out = asyncio.run(gw_app._admit_bound_paths(
        conn, bound, lambda text, level="info": said.append(text),
        lambda level, stage, text: said.append(text), include_reads=include_reads))
    return out, said


def _folders(paths, mirrors):
    return [{"name": Path(p).name, "path": p, "hpc": gw_app._mirror_of(mirrors, p)} for p in paths]


def _layout(paths):
    return merge_cellranger_layouts([(Path(p).name, gw_app._cellranger_layout_local(Path(p)))
                                     for p in paths])


def test_a_run_copies_no_bam_and_says_so(delivery, tmp_path):
    conn = _conn(tmp_path)
    sample = str(delivery / "lab" / "Sample2_Ddx41")
    (_, mirrors), said = _admit(conn, [sample])
    remote, there = mirrors[sample]
    assert f"{remote}/outs/filtered_feature_bc_matrix.h5" in conn.executor.files
    assert f"{remote}/outs/{BAM}" not in conn.executor.files and f"outs/{BAM}" not in there
    note = next(s for s in said if s.startswith("ℹ Not copied"))
    assert "2 read-alignment file(s) of Sample2_Ddx41" in note and "nuclear fraction" in note
    # The delivery is described from the original here, which has the BAM: the record says where
    # CellQC reads it, and why it is not there.
    layout = _layout([sample])
    assert layout["libraries"][0]["bam"] is True
    assert gw_app._mark_held_reads(layout, _folders([sample], mirrors), mirrors)
    lib = layout["libraries"][0]
    assert (lib["bam"], lib["bam_held"], lib["bam_bytes"]) == (False, True, 2000)
    assert layout["all_have_bam"] is False
    assert not gw_app._mark_held_reads(layout, _folders([sample], mirrors), mirrors)   # settled


def test_a_run_that_asks_for_the_reads_copies_them(delivery, tmp_path):
    conn = _conn(tmp_path)
    sample = str(delivery / "lab" / "Sample2_Ddx41")
    (_, mirrors), said = _admit(conn, [sample], include_reads=True)
    remote, there = mirrors[sample]
    assert f"{remote}/outs/{BAM}" in conn.executor.files and f"outs/{BAM}.bai" in there
    assert not any(s.startswith("ℹ Not copied") for s in said)
    layout = _layout([sample])
    assert not gw_app._mark_held_reads(layout, _folders([sample], mirrors), mirrors)
    assert layout["libraries"][0]["bam"] is True and "bam_held" not in layout["libraries"][0]
    # The next run of the session asks for nothing: the BAM already there stays and is read.
    (_, mirrors), said = _admit(conn, [sample])
    assert f"outs/{BAM}" in mirrors[sample][1] and not any(s.startswith("ℹ Not copied") for s in said)


def test_a_reply_asking_for_the_nuclear_fraction_brings_the_bam_in(delivery, tmp_path):
    """A saved plan goes on in a later call: its data is copied again (``_restage_server_data``),
    with the BAM once the user's reply asked for it, and the recorded delivery follows."""
    conn = _conn(tmp_path)
    one, two = (str(delivery / "lab" / s) for s in ("Sample1_WT", "Sample2_Ddx41"))
    (_, mirrors), _ = _admit(conn, [one, two])
    folders = _folders([one, two], mirrors)
    layout = _layout([one, two])
    gw_app._mark_held_reads(layout, folders, mirrors)
    art = tmp_path / "run" / "artifacts"
    decisions = {"input_folders": folders, "hpc_dataset_root": folders[0]["hpc"]}
    gw_app._record_input_layout(decisions, layout, art / "data")
    assert "NO NUCLEAR FRACTION for Sample1_WT, Sample2_Ddx41" in \
        decisions["dataset_result"]["input_layout_hint"]
    saved = json.loads(json.dumps(decisions))                     # as run_state.json keeps it
    made = asyncio.run(gw_app._restage_server_data(conn, saved, lambda *a, **k: None,
                                                   lambda *a, **k: None, include_reads=True))
    gw_app._restaged_reads(saved, made, art)
    assert all(lib["bam"] and not lib["bam_held"] for lib in saved["cellranger_layout"]["libraries"])
    hint = saved["dataset_result"]["input_layout_hint"]
    assert "every library has its BAM" in hint and "NO NUCLEAR FRACTION" not in hint
    on_disk = json.loads((art / "data" / "dataset_results.json").read_text())
    assert on_disk["cellranger_layout"]["all_have_bam"] is True


def test_the_planner_hint_says_when_there_is_no_nuclear_fraction(delivery):
    sample = str(delivery / "lab" / "Sample2_Ddx41")
    layout = _layout([sample])
    every = cellranger_layout_hint(layout)
    assert "every library has its BAM" in every and "and the nuclear fraction from the BAM" in every
    assert "NO NUCLEAR FRACTION" not in every
    lib = layout["libraries"][0]
    lib.update(bam=False, bam_held=True, bam_bytes=2000)
    held = cellranger_layout_hint(layout)
    assert "the BAM of Sample2_Ddx41 stays on the server: not copied to HPC3" in held
    assert "but NOT the nuclear fraction" in held and "from the BAM;" not in held
    assert "NO NUCLEAR FRACTION for Sample2_Ddx41" in held and "Say so in the plan" in held
    assert "the user can ask for the nuclear fraction" in held
    # A delivery that has no BAM at all (a 10x Cloud download): nothing to ask for.
    lib.update(bam=False, bam_held=False)
    none = cellranger_layout_hint(layout)
    assert "; no BAM." in none and "NO NUCLEAR FRACTION for Sample2_Ddx41" in none
    assert "the user can ask" not in none


# --- the QC reply -----------------------------------------------------------------------------


def test_the_qc_reply_says_why_there_is_no_nuclear_fraction(tmp_path):
    from tests.test_cellqc_upload_names import _art, _layout as upload_layout, _lib, _qc, _result, _upload
    from aiscientist.gateway.app import _brief_qc_lines, _qc_chat_reply, _qc_step_outcome
    layout = upload_layout(_upload("1f2e", "Sample1_WT"), _upload("9c0d", "Sample2_Ddx41"))
    held, kept = layout["libraries"]
    held.update(bam=False, bam_held=True, bam_bytes=int(15.6 * 1024 ** 3))
    art = _art(tmp_path, layout)
    with_nf = {**_lib("original_2"), "nuclear_fraction_median": 0.31,
               "nuclear_fraction_iqr": [0.2, 0.4]}
    result = _result(_qc(_lib("original"), with_nf))
    reply = _qc_chat_reply(art, result)
    assert ("- **Nuclear fraction not computed** for Sample1_WT: the BAM (15.6 GB) stayed on the "
            "server and was not copied to HPC3") in reply
    assert "To have it, ask for the nuclear fraction" in reply and "Sample2_Ddx41: the BAM" not in reply
    brief = "\n".join(_brief_qc_lines(_qc_step_outcome(result), art))
    assert "**Nuclear fraction not computed** for Sample1_WT" in brief
    assert "Nuclear fraction (share of intronic reads): median 0.31" in brief
    # A delivery without a BAM: not available, and nothing to ask for.
    held.update(bam_held=False)
    kept.update(bam=False)
    art2 = _art(tmp_path / "two", layout)
    reply = _qc_chat_reply(art2, _result(_qc(_lib("original"), _lib("original_2"))))
    assert ("- **Nuclear fraction not available** for Sample1_WT, Sample2_Ddx41: the delivery has "
            "no indexed BAM") in reply and "not computed" not in reply


def test_a_library_with_its_bam_gets_no_such_line(tmp_path):
    from tests.test_cellqc_upload_names import _art, _layout as upload_layout, _lib, _upload
    art = _art(tmp_path, upload_layout(_upload("1f2e", "Sample1_WT")))
    assert gw_app._nuclear_fraction_missing(art, [{**_lib("Sample1_WT")}]) == []
    assert gw_app._nuclear_fraction_missing(None, [{**_lib("Sample1_WT")}]) == []
    # A recorded library that does not say whether it has a BAM (an older or partial record).
    unknown = {"libraries": [{"sample": "Sample1_WT"}]}
    (art / "data" / "dataset_results.json").write_text(json.dumps({"cellranger_layout": unknown}))
    assert gw_app._nuclear_fraction_missing(art, [{**_lib("Sample1_WT")}]) == []
