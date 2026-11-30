"""What the model is told about an MCP tool: the short part of its reviewed description.

Two servers append a tool's whole documentation page to its description: scrna-analysis adds
``spec["documentation"]`` and literature adds ``descriptions/<tool>.md``, each after a heading
``# <tool name>``. Sent on every Scientist turn for every tool, those pages were about 40,000
characters, and most of it repeats the parameter schema (RCHENLAB/AiScientist issue 155). The
description sent to the model is the part before that heading. The complete text stays on the tool
(``HarnessTool.documentation``) and ``read_tool_source`` returns it, so nothing in the reviewed
snapshot becomes unreachable, and the snapshots, images and pins do not change.

A few rules a correct call needs are written only in a page. Until the server's own short part
says them (aiscientist-mcp, step 3 of issue 155), ``CARRIED`` copies those sentences, word for word,
from the page into what is sent. Tests check that each one is still in its page and that none is
already in the short part, which is when its entry is removed.
"""
from __future__ import annotations

# ``{(server, tool wire name): (sentence copied from the page, ...)}``, appended in this order.
# Reviewed against scrna-analysis 0.0.6 and literature 0.0.4 (issue 155, step 4): of the 15 tools
# with a page, these are the rules a correct call or plan needs that the short part does not state.
# The other ten short parts already say what a call needs (run_pseudobulk_de's, for example, tells
# run_enrichment and run_gsea_prerank to pick up its tables).
CARRIED: dict[tuple[str, str], tuple[str, ...]] = {
    # Running QC on run_cellqc's checkpoint filters the cells twice; the tool does not refuse it.
    ("scrna-analysis", "run_scanpy_qc"): (
        "After `run_cellqc`: it already wrote the filtered, normalised checkpoint. Running this tool on top "
        "would filter a second time with different thresholds.",),
    ("literature", "literature_search"): (
        "Only cite returned identifiers.",),
    ("literature", "search_corpus"): (
        "No matches is a failed lookup, not evidence that a biomedical association is false.",),
    ("literature", "deep_literature"): (
        "Ask a complete biomedical question rather than a bag of identifiers.",
        "To curate a gene list across corpus passages use `extract_haploinsufficient_genes`; one RAG answer "
        "is not a whole-corpus scan.",),
    ("literature", "extract_haploinsufficient_genes"): (
        "A bounded smoke run demonstrates execution, not exhaustive recall or scientific completeness.",),
}


def split_documentation(name: str, text: str) -> tuple[str, str]:
    """``(short, page)``: ``text`` cut at the tool's documentation heading, ``# <name>`` on its own line
    after a blank line. ``short + "\\n\\n" + page == text`` when there is a page; ``(text, "")`` otherwise."""
    marker = "\n\n# " + name
    start = text.find(marker)
    while start != -1:
        end = start + len(marker)
        if end == len(text) or text[end] == "\n":
            return text[:start], text[start + 2:]
        start = text.find(marker, start + 1)
    return text, ""


def normalized(text: str) -> str:
    return " ".join(text.split())


def sent_description(server: str, entry: dict) -> str:
    """The short part of a snapshot entry's description, plus the sentences ``CARRIED`` from its page."""
    short, _page = split_documentation(entry["name"], entry["description"])
    carried = CARRIED.get((server, entry["name"]), ())
    return " ".join([short.strip(), *(normalized(sentence) for sentence in carried)])
