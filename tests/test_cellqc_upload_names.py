"""A CellQC run's answer names an uploaded Cell Ranger folder by its dataset (gateway/app.py).

Staging v0.4.26rc4, run 6dd4454c9af2: a 9-file Cell Ranger delivery uploaded with the Folder button
as the dataset ``Ddx41_sample2``, kept on the server as ``…/datasets/<uuid>/original/``. The CellQC
MCP server is given the folder's path only and names the library after the directory, so the answer
read "Quality control done — `run_cellqc` on original", then "Bound but not QC'd: Ddx41_sample2"
(the library it had QC'd), and the warnings said ``original``. The same chat's results block listed
``violin_cellqc_after_qc.png`` twice."""
from __future__ import annotations

import json
from pathlib import Path

from aiscientist.agents.research_lab import CriticVerdict, LabResult, LabRound
from aiscientist.gateway.app import (
    _artifact_items, _brief_qc_lines, _build_brief_report, _qc_bound_not_qcd, _qc_chat_reply,
    _qc_step_outcome)
from aiscientist.reporting.qc_summary import named_by_dataset
from aiscientist.reporting.verification import qc_section
from aiscientist.tools.api import (
    cellranger_directory_sample_names, describe_cellranger_layout, merge_cellranger_layouts)

_STORE = "/data/aiscientist/users/admin/datasets"
# The 9 files of the delivery, as the Folder button uploads them.
_DELIVERY = ("filtered_feature_bc_matrix.h5", "raw_feature_bc_matrix.h5", "molecule_info.h5",
             "metrics_summary.csv", "possorted_genome_bam.bam", "possorted_genome_bam.bam.bai",
             "web_summary.html", "cloupe.cloupe", "analysis.tar.gz")


def _upload(uuid: str, name: str, under: str = "") -> "tuple[str, dict | None]":
    """``(dataset name, layout)`` of a folder uploaded as ``name``, kept as ``<uuid>/original``."""
    root = f"{_STORE}/{uuid}/original"
    paths = [f"{root}/{under}{f}" for f in _DELIVERY]
    return name, describe_cellranger_layout(paths, root)


def _layout(*uploads: "tuple[str, dict | None]") -> dict:
    return merge_cellranger_layouts(list(uploads))


def _art(tmp_path: Path, layout: dict, metrics: "list[tuple[str, int]]" = ()) -> Path:
    art = tmp_path / "artifacts"
    for sub in ("data", "tables", "figures"):
        (art / sub).mkdir(parents=True)
    (art / "data" / "dataset_results.json").write_text(json.dumps({
        "dataset_path": layout["libraries"][0]["dir"] + "/filtered_feature_bc_matrix.h5",
        "cellranger_layout": layout}))
    if metrics:
        # CellQC's own table keeps CellQC's own sample ids.
        (art / "tables" / "cellqc_metrics.csv").write_text(
            "sampleid,filter_fail_mincount,filter_fail_minfeature,filter_fail_mito\n"
            + "".join(f"{s},{n},40,600\n" for s, n in metrics))
    return art


def _lib(sample: str, before: int = 15872, after_filter: int = 15200, kept: int = 14651) -> dict:
    return {"sample": sample, "cells_cellranger": before, "cells_after_filter": after_filter,
            "cells_after_doublets": kept, "frac_retained": round(kept / before, 4),
            "doublets_removed": after_filter - kept, "doublet_kappa": 0.07,
            "median_pct_mt": 0.77, "ambient_soupx_contamination_mean": 0.031,
            "removed_only_by": {"min_counts": 8, "min_features": 30, "max_pct_mt": 541,
                                "several_thresholds": 93}}


def _qc(*libs: dict, warnings: "list[str]" = (), excluded: "list[str]" = ()) -> dict:
    return {"status": "ok", "cells_before": sum(lib["cells_cellranger"] for lib in libs),
            "cells_after": sum(lib["cells_after_doublets"] for lib in libs), "genes_after": 32285,
            "thresholds": {"min_counts": 500, "min_features": 300, "max_pct_mt": 10},
            "warnings": list(warnings), "excluded_libraries": list(excluded),
            "libraries": list(libs)}


def _result(qc: dict) -> LabResult:
    step = "**Quality control with CellQC** — Run `run_cellqc` on the uploaded folder."
    return LabResult("Do CellQC quality control.", [step], [LabRound(
        1, 0, step, "QC", {"steps": [{"tool": "mcp_run_cellqc", "ok": True, "result": qc}]},
        CriticVerdict("accept", 0.8, "The library was QC'd."))], True, 1, "")


# The warnings CellQC writes, each naming its library by the sample id it ran under.
_WARNINGS = ["original: the two doublet callers agree poorly (kappa 0.07).",
             "original: max_pct_mt=10.0% alone removed 541 cells (3.4%). Check the threshold.",
             "original kept only 92% of its Cell Ranger cells; see original.h5ad and "
             "result/original_qc_report.html."]


def test_the_server_names_an_uploaded_folder_after_its_directory():
    one = _layout(_upload("1f2e", "Ddx41_sample2"))
    assert [lib["sample"] for lib in one["libraries"]] == ["Ddx41_sample2"]
    assert cellranger_directory_sample_names(one) == ["original"]
    # outs/ inside the folder: still the folder's own library, still the directory's name.
    outs = _layout(_upload("1f2e", "Ddx41_sample2", under="outs/"))
    assert [lib["sample"] for lib in outs["libraries"]] == ["Ddx41_sample2"]
    assert cellranger_directory_sample_names(outs) == ["original"]
    # Two uploads: both directories are "original", so the second comes back as original_2.
    two = _layout(_upload("1f2e", "Sample1_WT"), _upload("9c0d", "Sample2_KO"))
    assert [lib["sample"] for lib in two["libraries"]] == ["Sample1_WT", "Sample2_KO"]
    assert cellranger_directory_sample_names(two) == ["original", "original_2"]
    # A library in a subfolder keeps the subfolder's name either way.
    sub = _layout(_upload("1f2e", "Batch", under="Sample3/outs/"))
    assert cellranger_directory_sample_names(sub) == [lib["sample"] for lib in sub["libraries"]] == ["Sample3"]
    # A recorded layout without directories (older runs) keeps its names.
    assert cellranger_directory_sample_names({"libraries": [{"sample": "Sample1_WT"}]}) == ["Sample1_WT"]


def test_qc_reply_names_an_uploaded_folder_by_its_dataset(tmp_path):
    art = _art(tmp_path, _layout(_upload("1f2e", "Ddx41_sample2")), metrics=[("original", 12)])
    result = _result(_qc(_lib("original"), warnings=_WARNINGS))
    reply = _qc_chat_reply(art, result)
    assert reply.startswith("**Quality control done** — `run_cellqc` on Ddx41_sample2.\n")
    assert "- **14,651 of 15,872 cells kept (92.3%)**" in reply
    # The library it QC'd is not listed as left out.
    assert "Bound but not QC'd" not in reply
    assert _qc_bound_not_qcd(art, _qc(_lib("original"))) == []
    # The warnings name the dataset; the file names CellQC wrote keep their own.
    assert "- ⚠️ Ddx41_sample2: Doublet filtering needs review" in reply
    assert "- ⚠️ Ddx41_sample2: max_pct_mt=10.0% alone removed 541 cells" in reply
    assert ("- ⚠️ Ddx41_sample2 kept only 92% of its Cell Ranger cells; see original.h5ad and "
            "result/original_qc_report.html.") in reply
    assert "original" not in reply.replace("original.h5ad", "").replace("original_qc_report", "")


def test_short_report_names_the_library_by_its_dataset_and_reads_cellqc_metrics(tmp_path):
    art = _art(tmp_path, _layout(_upload("1f2e", "Ddx41_sample2")), metrics=[("original", 12)])
    result = _result(_qc(_lib("original"), warnings=_WARNINGS[:2]))
    lines = "\n".join(_brief_qc_lines(_qc_step_outcome(result), art))
    assert "| Ddx41_sample2 | 15,872 | 15,200 | 14,651 |" in lines
    # CellQC's metrics table is still found under CellQC's name: the totals come from it.
    assert "- **Ddx41_sample2** — the count, gene and mitochondrial filters removed 672 cells: " \
           "8 only for too few counts (12 in total)" in lines
    assert "- Ddx41_sample2: max_pct_mt=10.0% alone removed" in lines
    assert "Bound but not QC'd" not in lines
    md = _build_brief_report(art, "Do CellQC quality control.", result)
    assert "Ddx41_sample2: 15872 → 15200 → 14651" in md
    assert "`original`" not in md and "| original |" not in md and "on original" not in md


def test_two_uploaded_folders_are_each_named_and_a_left_out_one_is_still_listed(tmp_path):
    art = _art(tmp_path, _layout(_upload("1f2e", "Sample1_WT"), _upload("9c0d", "Sample2_KO")))
    both = _qc(_lib("original"), _lib("original_2", 12000, 11500, 11000),
               warnings=["original_2: mean ambient contamination 30% (SoupX)."])
    reply = _qc_chat_reply(art, _result(both))
    assert reply.startswith("**Quality control done** — `run_cellqc` on Sample1_WT, Sample2_KO.\n")
    assert "| Sample1_WT |" in reply and "| Sample2_KO |" in reply
    assert "- ⚠️ Sample2_KO: mean ambient contamination 30% (SoupX)." in reply
    assert "Bound but not QC'd" not in reply
    # Only the first was QC'd (`samples` chose it): the second is the one left out.
    one = _qc(_lib("original"))
    assert _qc_bound_not_qcd(art, one) == ["Sample2_KO"]
    assert "- **Bound but not QC'd:** Sample2_KO." in _qc_chat_reply(art, _result(one))


def test_a_result_that_names_libraries_by_dataset_is_left_as_it_is(tmp_path):
    layout = _layout(_upload("1f2e", "Ddx41_sample2"))
    named = _qc(_lib("Ddx41_sample2"), warnings=["Ddx41_sample2: kept 92%."])
    assert named_by_dataset(named, layout) is named
    # A library CellQC excluded is named too.
    excluded = _qc(_lib("original"), excluded=["original"])
    assert named_by_dataset(excluded, layout)["excluded_libraries"] == ["Ddx41_sample2"]
    # A name that is not the folder's is not touched.
    assert named_by_dataset(_qc(_lib("Sample9")), layout)["libraries"][0]["sample"] == "Sample9"
    art = _art(tmp_path, layout)
    assert _qc_chat_reply(art, _result(named)).startswith(
        "**Quality control done** — `run_cellqc` on Ddx41_sample2.\n")


def test_verification_reconciles_the_library_by_its_dataset_name():
    layout = _layout(_upload("1f2e", "Ddx41_sample2"))
    rounds = _result(_qc(_lib("original"))).to_dict()["rounds"]
    lines, _ = qc_section(rounds, layout)
    assert any(line.startswith("- Ddx41_sample2: 15,872 → 15,200") for line in lines)
    assert not any("original" in line for line in lines)


def test_results_block_lists_an_mcp_figure_once(tmp_path):
    art = tmp_path / "artifacts"
    png = b"\x89PNG violin"
    for rel in ("figures/violin_cellqc_after_qc.png",
                "mcp/cellqc/default/figures/violin_cellqc_after_qc.png",
                "extra/mcp/cellqc/qc2/figures/violin_cellqc_after_qc.png",
                "mcp/cellqc/default/tasks/a1/run_cellqc.json"):
        (art / rel).parent.mkdir(parents=True, exist_ok=True)
        (art / rel).write_bytes(png)
    # A different file under the same name in the MCP folder is not a copy: it stays.
    (art / "mcp/cellqc/default/data").mkdir(parents=True)
    (art / "data").mkdir()
    (art / "mcp/cellqc/default/data/cellqc_result.json").write_text('{"files": []}')
    (art / "data/cellqc_result.json").write_text('{"files": [], "path": "result/cellqc"}')
    items = _artifact_items(art, "admin", "6dd4454c9af2")
    urls = [i["url"] for i in items]
    figures = [i for i in items if i["kind"] == "image"]
    assert [f["url"] for f in figures] == [
        "/api/file/admin/6dd4454c9af2/figures/violin_cellqc_after_qc.png"]
    assert "/api/file/admin/6dd4454c9af2/mcp/cellqc/default/tasks/a1/run_cellqc.json" in urls
    assert "/api/file/admin/6dd4454c9af2/mcp/cellqc/default/data/cellqc_result.json" in urls
    assert "/api/file/admin/6dd4454c9af2/data/cellqc_result.json" in urls
    assert len(items) == 4
