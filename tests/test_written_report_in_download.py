"""The written report as it reaches a run's download (RCHENLAB/AiScientist#152, item 5).

Two decisions are pinned here. The download leaves the workflow schematic out, so the bundle's copy of
``report.md`` and ``technical_report.md`` no longer embeds it: the image and the caption written
beside it go, and any other link that would lead nowhere in the folder keeps only its words; the
folder's check reads the links of ``results/report/*.md`` as it reads the summary's. And the internal
number check ("Verification") is not part of the written report: it is ``report/verification.md`` and
the end of the technical report."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiscientist.reporting import report_folder as R

PLAN = "plan: 1\nrequest: CRYAA and CRYAB by cell type\nsteps: []\n"
REPORT = """# Lens crystallins by cell type

## Methods

The five steps are drawn below.

![Figure 1. Workflow diagram of the five planned steps](figures/workflow.png){width=90%}

*Figure 1. Workflow diagram of the five planned steps*

## Results

![Figure 2. Dot plot of CRYAA and CRYAB by cell type](figures/dotplot.png)

Figure 2 shows CRYAA highest in lens fibre cells; see [the summary table](tables/summary.csv) and
[the schematic's source](figures/workflow.dot).
"""


def _run(tmp_path: Path, report: str = REPORT, technical: str | None = None) -> Path:
    run = tmp_path / "1843e2dfdfe0"
    files = {"artifacts/report/plan.yaml": PLAN,
             "artifacts/report/report.md": report,
             "artifacts/report/report.pdf": b"%PDF-1.4 with the workflow figure",
             "artifacts/report/report.docx": b"PK docx with the workflow figure",
             "artifacts/report/technical_report.md": (technical if technical is not None
                                                      else report.replace("# Lens", "# Technical: Lens")),
             "artifacts/figures/workflow.png": b"\x89PNG workflow",
             "artifacts/figures/workflow.dot": "digraph {}",
             "artifacts/figures/dotplot.png": b"\x89PNG dot",
             "artifacts/tables/summary.csv": "gene,celltype\nCRYAA,fibre\n"}
    for rel, content in files.items():
        path = run / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return run


# --- B: the bundle's copy of the written report links only to what the folder holds ---------------

def test_the_bundles_reports_no_longer_embed_the_workflow_schematic(tmp_path):
    run = _run(tmp_path)
    dest = tmp_path / "download"
    assert R.build_report_folder(run, dest) == []
    for name in ("report.md", "technical_report.md"):
        md = (dest / "results/report" / name).read_text()
        assert "workflow" not in md.lower(), name                   # the image, its caption, the .dot link
        assert "Figure 1." not in md
        assert "![Figure 2. Dot plot of CRYAA and CRYAB by cell type](../figures/dotplot.png)" in md
        assert "Figure 2 shows CRYAA highest" in md                 # prose about a figure is not a caption
        assert "[the summary table](../tables/summary.csv)" in md
        assert "and\nthe schematic's source." in md                  # its words, without the link
        assert "\n\n\n" not in md
        assert md.index("The five steps are drawn below.\n\n## Results") > 0
    # the rendered documents are the run's, as they were rendered
    assert (dest / "results/report/report.pdf").read_bytes() == b"%PDF-1.4 with the workflow figure"
    assert (dest / "results/report/report.docx").read_bytes() == b"PK docx with the workflow figure"
    # the run's own report is untouched
    assert (run / "artifacts/report/report.md").read_text() == REPORT
    assert not any("workflow" in p.name for p in dest.rglob("*"))


@pytest.mark.parametrize("figure,kept", [
    # the placeholder line a writer leaves before the image (the review of run 1843e2dfdfe0)
    ("[Figure 1. Workflow diagram]\n![Figure 1. Workflow diagram](figures/workflow.png)\n", ""),
    # the fallback gallery: a bold title, then the image
    ("**Workflow**\n\n![Workflow](figures/workflow.png){width=85%}\n", ""),
    # a caption in bold under an image whose alt text has no number
    ("![](figures/workflow.png)\n**Figure 1.** The steps.\n", ""),
    # a sentence about the figure is not its caption
    ("![Figure 1. Steps](figures/workflow.png)\n\nFigure 1 shows the steps.\n", "Figure 1 shows the steps.\n"),
    # nor is another figure's caption next to it
    ("![Figure 2. Dot plot](figures/dotplot.png)\n*Figure 2. Dot plot*\n\n![Figure 1. Steps](figures/workflow.png)\n",
     "![Figure 2. Dot plot](../figures/dotplot.png)\n*Figure 2. Dot plot*\n"),
    # an image inside a sentence goes, the sentence stays
    ("Drawn here ![w](figures/workflow.png) for reference.\n", "Drawn here  for reference.\n"),
])
def test_a_figure_that_leads_nowhere_goes_with_its_caption(tmp_path, figure, kept):
    report = "# R\n\nBefore.\n\n" + figure + "\nAfter.\n"
    run = _run(tmp_path, report, technical="# T\n")
    dest = tmp_path / "download"
    assert R.build_report_folder(run, dest) == []
    md = (dest / "results/report/report.md").read_text()
    assert md == "# R\n\nBefore.\n\n" + kept + ("\n" if kept else "") + "After.\n", md


def test_links_to_nothing_in_the_folder_keep_their_words(tmp_path):
    report = ("# R\n\nSee [the log](process/transcript.md), [a file of the server](/data/aiscientist/x.csv), "
              "[the table](tables/summary.csv#row-2), [a site](https://example.org) and [above](#r).\n")
    run = _run(tmp_path, report, technical="# T\n")
    dest = tmp_path / "download"
    assert R.build_report_folder(run, dest) == []
    md = (dest / "results/report/report.md").read_text()
    assert md == ("# R\n\nSee the log, a file of the server, [the table](../tables/summary.csv#row-2), "
                  "[a site](https://example.org) and [above](#r).\n")


def test_the_folder_check_reads_the_written_reports_links(tmp_path):
    run = _run(tmp_path)
    dest = tmp_path / "download"
    assert R.build_report_folder(run, dest) == []
    (dest / "results/report/report.md").write_text(
        "![gone](../figures/missing.png) [out](../../../outside.txt) [ok](../figures/dotplot.png) "
        "[site](https://example.org)\n")
    (tmp_path / "outside.txt").write_text("not in the folder")
    problems = R.check_report_folder(dest)
    assert problems == [
        "results/report/report.md links to ../figures/missing.png, which is not in the report",
        "results/report/report.md links to ../../../outside.txt, which is not in the report"]
    # The check before this change read only summary.md and plan.md: a report link to the workflow
    # schematic, as the run's own report has it, is caught now.
    (dest / "results/report/report.md").write_text(REPORT)
    assert any("links to figures/workflow.png" in p for p in R.check_report_folder(dest))


# --- C: the number check is the technical report's, not the written report's ------------------------

def _write_report(tmp_path, monkeypatch, *, brief: bool):
    from aiscientist.gateway import app as gw
    from aiscientist.reporting import report as reporting

    art = tmp_path / "artifacts"
    (art / "report").mkdir(parents=True)
    rendered: dict[str, str] = {}

    def render(md, out_dir, *, title, basename, **_kw):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{basename}.md").write_text(f"# {title}\n\n{md}", encoding="utf-8")
        rendered[basename] = md
        return {"status": "markdown_only", "md_path": str(out_dir / f"{basename}.md"),
                "pdf_path": None, "docx_path": None}

    statement = ("# How we know these results are correct\n\n## 1. Numbers in the report\n\n"
                 "84 numbers in the report were checked. **12** could not be traced.\n")
    summary = {"numbers_checked": 84, "numbers_exact": 70, "numbers_derived": 2, "numbers_printed": 0,
               "numbers_untraced": 12, "untraced": [], "unassigned_share": 0.6}
    body = "# Lens crystallins\n\n## Results\n\nCRYAA is in 84.2% of fibre cells.\n\n## References\n\n1. X.\n"
    monkeypatch.setattr(gw, "_wants_brief_report", lambda *_a: brief)
    monkeypatch.setattr(gw, "_build_report", lambda *_a, **_k: body)
    monkeypatch.setattr(gw, "_build_brief_report", lambda *_a, **_k: body)
    monkeypatch.setattr(gw, "_review_and_finalize_report", lambda md, *_a, **_k: md)
    monkeypatch.setattr(gw, "_verification_statement", lambda *_a, **_k: (statement, summary))
    monkeypatch.setattr(gw, "_postrender_text_check", lambda *_a, **_k: "")
    monkeypatch.setattr(gw, "_postrender_visual_check", lambda *_a, **_k: "")
    monkeypatch.setattr(gw, "_build_technical_report", lambda *_a, **_k: "# Technical report\n\nEvery step.\n")

    async def narrative(*_a, **_k):
        return True

    monkeypatch.setattr(gw, "_write_report_narrative", narrative)
    monkeypatch.setattr(reporting, "build_pdf_report", render)
    result = SimpleNamespace(final_answer="CRYAA is in 84.2% of fibre cells.", agenda=[], rounds=[],
                             design_background=[], claim_audit={})
    said: list[str] = []
    asyncio.run(gw._write_report(None, art, result, "CRYAA and CRYAB by cell type",
                                 complete_fn=lambda *_a, **_k: "", report_render_fn=None,
                                 emit=lambda _lvl, _src, text, *_a, **_k: said.append(text),
                                 say_key=lambda *_a, **_k: None))
    return rendered, said


@pytest.mark.parametrize("brief", [False, True])
def test_the_written_report_carries_no_verification_section(tmp_path, monkeypatch, brief):
    rendered, said = _write_report(tmp_path, monkeypatch, brief=brief)
    report = rendered["report"]                     # the text the PDF and DOCX are rendered from
    assert "Verification" not in report and "could not be traced" not in report
    assert "verification.md" not in report
    assert "84.2% of fibre cells" in report
    if not brief:
        technical = rendered["technical_report"]
        assert "## How we know these results are correct" in technical
        assert "**12** could not be traced" in technical
    else:
        assert "technical_report" not in rendered   # a short report has none; the statement is a file
    assert any("84 numbers checked" in line for line in said)     # the chat still says it
    on_disk = (tmp_path / "artifacts" / "report" / "report.md").read_text()
    assert "Verification" not in on_disk
