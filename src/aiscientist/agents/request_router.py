"""Which skill line a request goes to (RCHENLAB/AiScientist issue 21).

The composer has no Research / Chat / Corpus scan menu any more: the agent decides the route. There
are two lines:

- ``literature``: a general scientific question that published papers answer and that needs none of
  the user's data, such as what is known about a gene, a disease or a mechanism, or which genes cause
  a condition. It becomes a one-step plan: search PubMed, read the abstracts, answer with citations
  (``agents/literature_answer.py``).
- ``analysis``: everything else, which is the research lab. Any request to compute something, any
  question about the user's own data or results ("why is cluster 3 high in RHO"), a patient's
  phenotype to diagnose, a variant to annotate.

The model decides and code guards it. A wrong route costs one message, because every request starts
with a plan the user reviews, and a note on a literature plan is routed again. The two errors still
differ: a data question answered from the literature ignores the data. So ``literature`` needs a
confident verdict, a more confident one when data is attached or the chat already ran an analysis;
a question that names the user's data is an analysis whatever the model says; and when the model
cannot be asked or its reply cannot be read, the request is an analysis, which is what every request
was before, unless it plainly asks for the literature and nothing else.

The routing prompt is written for the smallest model a session may serve (Qwen3.6-35B-A3B): short
definitions, worked examples in English and Chinese, and a one-line JSON reply.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

from .loop_utils import safe_json_loads

LITERATURE = "literature"
ANALYSIS = "analysis"
ROUTES = (LITERATURE, ANALYSIS)

# The confidence a ``literature`` verdict needs: alone, and with data attached or an earlier
# analysis in the chat (where a question is more often about them).
LITERATURE_CONFIDENCE = 0.6
LITERATURE_CONFIDENCE_WITH_CONTEXT = 0.75

ROUTER_SYSTEM = (
    "You route one message in AiScientist, a research assistant for eye and single-cell biology. "
    "Every message goes to exactly one line:\n"
    '- "literature": a general scientific question that published papers answer, needing none of '
    "the user's data and no computation: what is known about a gene, protein, disease, cell type, "
    "pathway, drug or mechanism; which genes cause a condition; what the evidence says; what a "
    "term, score, threshold or method means in general; a summary of recent papers. It is answered "
    "by a PubMed search with cited papers.\n"
    '- "analysis": anything that needs computation, data or analysis results: analyse, run, QC, '
    "cluster, annotate, normalise, integrate, compare groups, find differential or marker genes, "
    "plot, score, re-run or change a step; any question about the user's own data, files, samples, "
    "clusters, cells, variants or results; a patient's symptoms or phenotype to diagnose or to rank "
    "genes for; a VCF or variant to annotate.\n"
    "Rules:\n"
    '1. A message that refers to the user\'s data or results ("my data", "this dataset", "cluster 3", '
    '"these cells", "the samples I uploaded") is "analysis", even when it also asks for literature.\n'
    '2. A message that asks for an analysis AND a literature search is "analysis" (the analysis plan '
    "includes a literature step).\n"
    '3. With data attached or an earlier analysis in the chat, choose "literature" only when the '
    "message clearly does not need them.\n"
    '4. When unsure, choose "analysis".\n'
    "Examples:\n"
    '- "What is known about DDX41 in the retina?" -> literature\n'
    '- "Which genes cause Leber congenital amaurosis?" -> literature\n'
    '- "Summarize recent papers on Müller glia reprogramming in zebrafish" -> literature\n'
    '- "RHO 突变如何导致视网膜色素变性？" -> literature\n'
    '- "Is there evidence that ABCA4 haploinsufficiency causes disease?" -> literature\n'
    '- "Run QC on my two samples and cluster them" -> analysis\n'
    '- "Why is cluster 3 high in RHO?" -> analysis\n'
    '- "Find the marker genes of each cell type and check the literature on the top ones" -> analysis\n'
    '- "A patient has night blindness, constricted visual fields and bone-spicule pigment. Likely '
    'diagnosis?" -> analysis\n'
    '- "Annotate the variants in this VCF" -> analysis\n'
    '- "帮我比较一下两组样本里视杆细胞的差异表达基因" -> analysis\n'
    "Reply with ONLY one line of JSON: "
    '{"route": "literature" or "analysis", "confidence": 0.0 to 1.0, "reason": "at most 12 words"}'
)

# A message that names the user's own data or results. Rule 1 of the prompt, enforced: a question
# about the data must see the data, whatever the model answered.
_REFERS_TO_DATA = re.compile(
    r"\b(?:my|our|this|these|the\s+attached|the\s+uploaded|the\s+loaded)\s+"
    r"(?:data(?:set)?s?|files?|samples?|cells?|clusters?|results?|matrix|matrices|libraries|"
    r"h5ad|vcf|counts?|run|analysis|umap|plots?|figures?|report)\b"
    r"|\bcluster\s*#?\d+\b|\b(?:i|we)\s+(?:uploaded|attached|sequenced|profiled)\b"
    r"|\bin\s+(?:my|our|the)\s+(?:data|dataset|samples?|results?)\b"
    r"|我的数据|这个数据|这份数据|该数据|数据集里|这些细胞|这些样本|我上传|上传的|第\s*\d+\s*(?:个)?簇|cluster\s*\d+",
    re.IGNORECASE)

# The deterministic floor, used only when the model cannot be asked or its reply cannot be read.
# Literature only when the message plainly asks for it and asks for nothing that computes.
_LITERATURE_ASK = re.compile(
    r"\b(?:literature|papers?|publications?|published|pubmed|europe\s*pmc|review\s+(?:of|on)|"
    r"what\s+is\s+known|what'?s\s+known|what\s+do\s+we\s+know|is\s+there\s+(?:any\s+)?evidence|"
    r"evidence\s+(?:for|that|on|of)|which\s+genes\s+cause|what\s+genes\s+cause|genes?\s+(?:that|which)\s+cause)\b"
    r"|文献|论文|已知|研究进展|综述|哪些基因(?:会)?导致",
    re.IGNORECASE)
_ANALYSIS_ASK = re.compile(
    r"\b(?:analy[sz]e|analysis|run|re-?run|cluster(?:ing)?|qc|quality\s+control|annotat\w*|"
    r"normali[sz]\w*|integrat\w*|differential(?:ly)?|marker\s+genes?|plot\w*|umap|heatmap|"
    r"dot\s*plot|compare|comparison|score|upload\w*|vcf|h5ad|fastq|patient|diagnos\w*|phenotype)\b"
    r"|分析|聚类|注释|质控|比较|画图|作图|打分|差异表达|患者|诊断|表型|上传",
    re.IGNORECASE)


# The lab's own paper collection, named in a question (RCHENLAB/AiScientist issue 46): "RetiGene papers",
# "the corpus", "the lab's corpus". A question about those papers is answered from them alone. Anatomy
# that happens to be called a corpus (the corpus callosum) is not the collection.
_NAMES_CORPUS = re.compile(
    r"\bretigene\b"
    r"|\b(?:the|this|our|lab'?s|indexed)\s+(?:(?:lab'?s|literature|paper|papers'?|text|retinal)\s+)?corpus\b"
    r"(?!\s+(?:callosum|luteum|cavernosum|spongiosum|striatum|albicans))"
    r"|\bcorpus\s+(?:papers?|scan|search|curation)\b"
    r"|\bthe\s+lab'?s\s+(?:papers|paper\s+collection)\b"
    r"|语料库",
    re.IGNORECASE)
# The public sources, named. ``\b`` is not usable at the edge of a Latin name here: a CJK character
# is a word character too, so "\bpubmed\b" does not match in "也搜索PubMed". These names are bounded
# against Latin letters instead, which leaves them free to follow or precede Chinese text.
_PUBMED_NAME = (r"(?<![A-Za-z])(?:pubmed|medline|europe\s*pmc)(?![A-Za-z])"
                r"|\b(?:public|published|wider|broader|general)\s+literature\b"
                r"|\b(?:outside|beyond)\s+(?:the\s+)?(?:retigene|corpus)\b"
                r"|\bother\s+(?:papers|publications|literature)\b"
                r"|公开文献|其他文献")
# A question that asks for sources beyond the lab's papers as well: PubMed, the public literature.
_ASKS_PUBMED = re.compile(_PUBMED_NAME, re.IGNORECASE)
# ...and the same names under a refusal: "don't search PubMed", "no PubMed", "without PubMed",
# "不要搜 PubMed". Naming a source is not asking for it (RCHENLAB/AiScientist issue 59): a note that
# asks for PubMed to be LEFT OUT used to read as a note asking for it, and turned it on.
# The refusal must govern the name: at most two words between them, none of them a word that makes
# the negation lift a LIMIT instead ("not just RetiGene — also PubMed", "don't limit it to RetiGene,
# search PubMed too", "not limited to PubMed"), and no punctuation, which starts another clause.
_NEGATION = (r"\b(?:no|not|without|never|skip|exclude|omit|drop|avoid|stop|leave\s+out"
             r"|do\s+not|don['’]?t|doesn['’]?t)\b")
_NEGATION_GAP = (r"(?:\s+(?!(?:only|just|merely|solely|exclusively|limit\w*|restrict\w*|confin\w*"
                 r"|retigene|corpus)\b)[A-Za-z'’-]+){0,2}?\s+")
_NEGATION_ZH = r"(?:不要|不用|别|无需|不需要|去掉|排除|不再)(?:(?![只仅限])[^。.!?\n，,；;：:]){0,6}?"
_DROP_PUBMED = re.compile(
    r"(?:" + _NEGATION + _NEGATION_GAP + r"|" + _NEGATION_ZH + r")(?:" + _PUBMED_NAME + r")",
    re.IGNORECASE)
# A message that asks for the lab's papers ALONE, rather than one that merely names them: naming
# them in a narrowing note ("focus on RetiGene mouse studies") must not drop PubMed from a plan the
# user already approved with it (issue 59). "only"/"just"/"limit to" under a negation lifts the
# limit instead ("not only the corpus", "don't limit it to RetiGene", "不要只看 RetiGene").
_NOT_BEFORE = r"(?<!\bnot\s)(?<!\bno\s)(?<!n't\s)(?<!n’t\s)"
_ONLY_CORPUS = re.compile(
    r"(?:" + _NOT_BEFORE + r"(?:\bonly\b|\bjust\b|\balone\b|\bsolely\b|\bexclusively\b|\bnothing\s+but\b"
    r"|\brestrict(?:\s+\w+){0,2}\s+to\b|\blimit(?:\s+\w+){0,2}\s+to\b|\bstick\s+to\b))"
    r"[^。.!?\n]{0,40}?(?:\bretigene\b|\bcorpus\b|语料库)"
    r"|(?:\bretigene\b|\bcorpus\b|语料库)[^。.!?\n]{0,20}?(?:\bonly\b|\balone\b)"
    r"|(?<!不)(?<!不要)(?<!别)只(?:搜索?|看|用|读)?[^。.!?\n]{0,10}?(?:retigene|语料库)"
    r"|(?<!不)仅(?:限)?[^。.!?\n]{0,10}?(?:retigene|语料库)",
    re.IGNORECASE)
# A message that LIFTS a limit to the lab's papers: "not just the RetiGene papers", "don't limit it
# to RetiGene", "not only the corpus", "不要只看 RetiGene". It asks for sources beyond them, as
# "beyond the RetiGene papers" does, and the one other source a literature plan has is PubMed. Read
# as a coverage request instead, it kept a RetiGene-only plan as it was.
_LIFTS_CORPUS_LIMIT = re.compile(
    r"\b(?:not|no|never|do\s+not|don['’]?t|doesn['’]?t)\s+(?:\w+\s+)?"
    r"(?:only|just|merely|solely|exclusively|limit\w*|restrict\w*|confin\w*|stick)\b"
    r"[^。.!?\n]{0,30}?(?:\bretigene\b|\bcorpus\b)"
    r"|(?:不要|不用|别|不)(?:只|仅)[^。.!?\n]{0,10}?(?:retigene|语料库)",
    re.IGNORECASE)
# Any other source a question can name: papers or the literature in general, a gene database, the
# web. A question that names one is about that source, not about the RetiGene papers.
_NAMES_OTHER_SOURCE = re.compile(
    r"\b(?:literature|publications?|published|papers?|articles?|studies|reviews|preprints?)\b"
    r"|\b(?:clingen|omim|gnomad|decipher|clinvar|orphanet|hgmd|genereviews|uniprot|ensembl|panelapp|"
    r"retnet|databases?|wikipedia|the\s+(?:web|internet))\b"
    r"|文献|论文|数据库|网上",
    re.IGNORECASE)
# Something earlier in the chat that a question points at: "which of these genes", "the list above".
_POINTS_BACK = re.compile(
    r"\b(?:these|those|above|following|listed|aforementioned)\b|\b(?:this|that)\s+(?:list|table)\b"
    r"|这些|那些|上面|以上|上述|下列|以下",
    re.IGNORECASE)


# A question for RetiGene's gene table, not for its papers: what RetiGene itself curates about a gene
# (inheritance, phenotype, diseases, key papers). The table lookups answer it completely with no model
# reading; the papers' routes below would read passages or the whole corpus instead. Named outright
# (the table, or a lookup tool), or RetiGene as the one that lists / curates / records, and then only
# when the message names no papers.
_GENE_TABLE_NAMED = re.compile(
    r"\bretigene\b[^.?!\n]{0,60}?\b(?:gene[\s_-]+table|table|database|release)\b"
    r"|\b(?:gene[\s_-]+table|table|database)\b[^.?!\n]{0,40}?\bretigene\b"
    r"|\b(?:get_gene|find_genes)\b"
    r"|retigene[^。.!?\n]{0,12}基因表|基因表[^。.!?\n]{0,12}retigene",
    re.IGNORECASE)
_GENE_TABLE_SUBJECT = re.compile(
    r"\bretigene\s+(?:itself\s+)?(?:list(?:s|ed)?|curate[sd]?|record(?:s|ed)?|annotate[sd]?"
    r"|classif(?:y|ies|ied)|assign(?:s|ed)?|ha(?:s|ve)|contains?|includes?)\b"
    r"|\b(?:curated|listed|recorded|annotated|classified)\s+(?:in|by)\s+retigene\b"
    r"|\bretigene(?:'s|\s+gene)?\s+(?:entry|record|annotation|classification)\b",
    re.IGNORECASE)
_NAMES_PAPERS = re.compile(
    r"\b(?:papers?|corpus|literature|articles?|publications?|stud(?:y|ies)|passages?|sentences?)\b"
    r"|论文|文献|语料", re.IGNORECASE)
# The retigene-rag server, or one of its tools, named in the request ("Use the retigene-rag server's
# submit_curation ..."). Only names no other server has: get_genes, evaluate and write_report are
# words or names of other tools too. ``_`` is a word character, so ``\b`` keeps "submit_curation_x"
# out; the server's name may be written with a hyphen, an underscore or a space.
_NAMES_RETIGENE_TOOL = re.compile(
    r"\bretigene[\s_-]+rag\b"
    r"|\b(?:submit_curation|curation_status|list_curations|search_sentences|search_passages"
    r"|read_passage|get_evidence|get_gene|find_genes|find_mechanisms|get_mechanism_evidence"
    r"|build_mechanism_table)\b",
    re.IGNORECASE)
# RetiGene named by name. A question that names it is about the RetiGene papers or the gene table,
# which retigene-rag answers (issue 152); "the corpus" or "our local paper corpus" alone does not.
_NAMES_RETIGENE = re.compile(r"\bretigene\b", re.IGNORECASE)
# The literature MCP server (the read-evidence skill's), or one of its own tools, named in the
# request: "The literature MCP service is configured with our local paper corpus ..." (the skill's
# own eval, RCHENLAB/AiScientist issue 179), "run deep_literature on ...". A tool name is written
# with its underscores; "literature search" in words is the general activity, not the tool.
_NAMES_LITERATURE_SERVER = re.compile(
    r"\bliterature[\s_-]+(?:mcp|server|service)\b"
    r"|\bmcp[\s_-]+literature\b"
    r"|\b(?:literature_search|search_corpus|deep_literature|extract_haploinsufficient_genes"
    r"|literature_job_status)\b"
    r"|\bpaper[\s-]?qa\b",
    re.IGNORECASE)
# A request for the papers' own words: passages, quotes, verbatim text, excerpts ("give me the
# citations with the passages that say so", "whether a few top passages are enough", issue 179).
# The literature line answers from PubMed abstracts and a dozen passages it does not show; the
# read-evidence skill's tools retrieve the passages with their citations and coverage. "Sentences"
# are not here: the RetiGene papers' sentences are retigene-rag's ``search_sentences`` (issue 152).
_ASKS_PASSAGES = re.compile(
    r"\b(?:passages?|quot(?:e|es|ation|ations)|verbatim|excerpts?"
    r"|exact\s+(?:words|wording|text))\b"
    r"|原文|段落|引文",
    re.IGNORECASE)
# A cell-culture passage is not a passage of a paper: "passage 5 iPSC-RPE", "late-passage cells",
# "passage number". Removed before the passage words are looked for.
_CULTURE_PASSAGE = re.compile(
    r"\b(?:low|high|early|late|later|cell|culture|serial)[\s-]+passages?\b"
    r"|\bpassages?\s*(?:number|no\.?|#)?\s*\d+\b"
    r"|\bpassages?\s+(?:numbers?|cells?|cultures?|lines?)\b",
    re.IGNORECASE)
# A disease mechanism the gene-mechanism table holds besides haploinsufficiency (retigene-rag 0.0.11,
# RCHENLAB/AiScientist issue 152 item 6). Haploinsufficiency is left out on purpose: its gene list is the
# curation's, graded by the curator's rules.
_MECHANISMS = (
    ("dominant negative", re.compile(r"dominant[\s-]*negative|antimorph|显性负", re.IGNORECASE)),
    ("gain of function", re.compile(r"gain[\s-]+of[\s-]+(?:\w+[\s-]+)?function|\bgof\b|neomorph|hypermorph"
                                    r"|功能获得", re.IGNORECASE)),
    ("loss of function", re.compile(r"loss[\s-]+of[\s-]+(?:\w+[\s-]+)?function|\blof\b|hypomorph|amorphic"
                                    r"|功能丧失|功能缺失", re.IGNORECASE)),
)


def asks_gene_table(text: str) -> bool:
    """Does the message ask what RetiGene's gene table holds? ("Which genes does RetiGene list with
    autosomal dominant inheritance?", "What does the RetiGene gene table record about USH2A?") A
    message about the RetiGene papers, or about the user's own data, does not."""
    t = text or ""
    if _REFERS_TO_DATA.search(t):
        return False
    return bool(_GENE_TABLE_NAMED.search(t)) or bool(_GENE_TABLE_SUBJECT.search(t) and not _NAMES_PAPERS.search(t))


def names_corpus(text: str) -> bool:
    """Does the message name the lab's paper collection (the RetiGene corpus)?"""
    return bool(_NAMES_CORPUS.search(text or ""))


def names_retigene_tool(text: str) -> bool:
    """Does the message name the retigene-rag server or one of its own tools? ("Use the retigene-rag
    server's submit_curation to curate ...", "search_sentences for PRPF31")"""
    return bool(_NAMES_RETIGENE_TOOL.search(text or ""))


def names_retigene(text: str) -> bool:
    """Does the message name RetiGene itself ("the RetiGene papers", "RetiGene's table")?"""
    return bool(_NAMES_RETIGENE.search(text or ""))


def names_literature_server(text: str) -> bool:
    """Does the message name the literature MCP server or one of its own tools? ("The literature MCP
    service is configured with our local paper corpus ...", "use deep_literature")"""
    return bool(_NAMES_LITERATURE_SERVER.search(text or ""))


def asks_for_passages(text: str) -> bool:
    """Does the message ask for the papers' own words: passages, quotes, verbatim text, excerpts?
    ("... give me the citations with the passages that say so") A cell-culture passage is not one."""
    return bool(_ASKS_PASSAGES.search(_CULTURE_PASSAGE.sub(" ", text or "")))
def mechanism_of(text: str) -> str:
    """The disease mechanism other than haploinsufficiency that a message or a property names ("dominant
    negative", "gain of function", "loss of function"), or "" for none. The first one named wins."""
    t = text or ""
    hits = [(m.start(), name) for name, rx in _MECHANISMS if (m := rx.search(t))]
    return min(hits)[1] if hits else ""


def asks_for_pubmed(text: str) -> bool:
    """Does the message ask FOR PubMed or the public literature? A message that names it in order to
    refuse it ("don't search PubMed") does not (issue 59); one that lifts a limit to the RetiGene
    papers ("not just the RetiGene papers") does, as "beyond the RetiGene papers" does."""
    t = text or ""
    return (bool(_ASKS_PUBMED.search(t)) and not _DROP_PUBMED.search(t)) or bool(_LIFTS_CORPUS_LIMIT.search(t))


def asks_to_drop_pubmed(text: str) -> bool:
    """Does the message ask for PubMed to be left out? ("don't search PubMed", "不要搜 PubMed")"""
    return bool(_DROP_PUBMED.search(text or ""))


def asks_corpus_only(text: str) -> bool:
    """Does the message ask for the RetiGene papers ALONE? Naming them is not the same as asking for
    them alone: a note that narrows the topic ("focus on RetiGene mouse studies") leaves the sources
    the user approved (issue 59). Refusing PubMed asks for the corpus alone too."""
    t = text or ""
    return bool(_ONLY_CORPUS.search(t)) or (asks_to_drop_pubmed(t) and not _ASKS_PUBMED.search(
        _DROP_PUBMED.sub("", t)))


# A message that asks for more sources than a search's usual budget: "without limiting the answer to
# 12 papers", "every relevant paper", "the complete list" (RCHENLAB/AiScientist issue 60). It asks for
# COVERAGE, never for a different source, so it never changes the sources the plan has (issue 59).
_ASKS_MORE_COVERAGE = re.compile(
    r"\b(?:no|not|without|don['’]?t|do\s+not)\s+(?:\w+\s+){0,2}?"
    r"(?:limit\w*|cap(?:ped|ping)?|restrict\w*|truncat\w*|maximum)\b"
    r"|\b(?:unlimited|exhaustive(?:ly)?)\b"
    r"|\b(?:all|every|each)\s+(?:(?:the|relevant|available|indexed)\s+){0,2}"
    r"(?:papers?|articles?|passages?|publications?|sources?|studies)\b"
    r"|\b(?:more\s+than|beyond|over|at\s+least)\s+\d{1,4}\s*(?:papers?|passages?|articles?|sources?)\b"
    r"|\b(?:whole|entire|full)\s+(?:retigene\s+)?(?:corpus|collection)\b"
    r"|\bcomplete\s+(?:list|table|set)\b"
    r"|不限|不要限制|不局限|全部(?:文献|论文|文章)|所有(?:文献|论文|文章)|完整(?:列表|清单)|穷尽"
    r"|增加(?:覆盖面?|范围)|扩大(?:覆盖面?|范围|检索)|多(?:读|搜|找)(?:一些|点|些)|更多(?:文献|论文|文章|篇)",
    re.IGNORECASE)


# The clause a coverage request is written as, whole: "(and) without limiting the answer to 12
# papers". Removed from the text that is SEARCHED, so that "without", "limiting" and "answer" do not
# rank passages of their own (RCHENLAB/AiScientist issue 60: they matched 2714, 1645 and 46 passages
# in run 73f1758c07de). Only a refusal of a limit is stripped; "all the papers on X" is left alone,
# because there the words are the question's own subject.
_COVERAGE_CLAUSE = re.compile(
    r"[,，;；]?\s*(?:and\s+|but\s+)?"
    r"(?:(?:no|not|without|don['’]?t|do\s+not)\s+(?:\w+\s+){0,2}?"
    r"(?:limit\w*|cap(?:ped|ping)?|restrict\w*|truncat\w*|maximum)"
    r"|\bunlimited\b|\bexhaustive(?:ly)?\b"
    r"|不限(?:制)?|不要限制|不局限)"
    r"[^,，.。;；?？!！\n]*",
    re.IGNORECASE)


def strip_coverage_request(text: str) -> str:
    """``text`` with a "do not limit me to N papers" clause removed: what the search should look for.
    The request is a budget, not something a paper can contain (issue 60)."""
    out = _COVERAGE_CLAUSE.sub(" ", text or "")
    out = re.sub(r"\s+([,，.。;；?？!！])", r"\1", " ".join(out.split()))
    return out.strip(" ,;，；") or " ".join((text or "").split())


def asks_for_more_coverage(text: str) -> bool:
    """Does the message ask for more sources than the search's usual budget? "without limiting the
    answer to 12 papers", "every relevant paper", "the complete list" (issue 60). A coverage request
    is not a source request: it leaves the sources the plan already has alone (issue 59)."""
    return bool(_ASKS_MORE_COVERAGE.search(text or ""))


def corpus_only(text: str) -> bool:
    """A question about the RetiGene papers that does not also ask for PubMed: it is answered from
    the corpus alone (issue 46). PubMed is added only when the message asks for it."""
    return names_corpus(text) and not asks_for_pubmed(text)


def names_no_source(text: str) -> bool:
    """The message names nothing to read and points at nothing earlier in the chat: not the RetiGene
    papers, not PubMed or the literature, no other papers, no database ("according to ClinGen"), not
    the user's data, not "these genes" or "the list above". A gene-list question of this kind is
    answered from the RetiGene papers (RCHENLAB/AiScientist issue 20)."""
    t = text or ""
    return not (names_corpus(t) or asks_for_pubmed(t) or _NAMES_OTHER_SOURCE.search(t)
                or refers_to_data(t) or _POINTS_BACK.search(t))


@dataclass(frozen=True)
class Route:
    """Where a request goes, and why. ``source`` is ``model`` (the verdict was used as given),
    ``guard`` (code overruled the model) or ``rules`` (the model gave nothing usable)."""

    route: str
    confidence: float
    reason: str
    source: str
    raw_route: str = ""          # what the model answered, before any guard

    @property
    def literature(self) -> bool:
        return self.route == LITERATURE

    def to_dict(self) -> dict:
        return {"route": self.route, "confidence": round(self.confidence, 2), "reason": self.reason,
                "source": self.source, **({"model_route": self.raw_route} if self.raw_route else {})}


def refers_to_data(text: str) -> bool:
    """Does the message name the user's own data or results?"""
    return bool(_REFERS_TO_DATA.search(text or ""))


def route_by_rules(question: str, *, has_data: bool = False, has_prior: bool = False) -> Route:
    """The floor: literature only for a plain literature ask with no data, no earlier analysis and
    nothing in it that computes; an analysis otherwise."""
    q = question or ""
    if (not has_data and not has_prior and _LITERATURE_ASK.search(q)
            and not _ANALYSIS_ASK.search(q) and not refers_to_data(q)):
        return Route(LITERATURE, LITERATURE_CONFIDENCE, "asks for the literature, and nothing to compute",
                     "rules")
    return Route(ANALYSIS, 0.5, "the default line", "rules")


def router_messages(question: str, *, data: Iterable[str] = (), prior_request: str = "") -> list[dict]:
    """The routing call: the system prompt, then what the chat holds and the message."""
    names = [str(n) for n in data if str(n or "").strip()]
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    held = f"{len(names)} item(s): {shown}" if names else "none"
    prior = " ".join(str(prior_request or "").split())[:300]
    user = (f"Data attached to this chat: {held}\n"
            f"Earlier analysis in this chat: {('“' + prior + '”') if prior else 'none'}\n"
            f"Message: {str(question or '').strip()[:4000]}")
    return [{"role": "system", "content": ROUTER_SYSTEM}, {"role": "user", "content": user}]


def parse_route(raw: str) -> "tuple[str, float, str] | None":
    """``(route, confidence, reason)`` from the model's reply, or None when it names no route.
    Tolerates a fenced block, a sentence around the JSON, a bare word, and a confidence given as a
    percentage or a string."""
    text = str(raw or "").strip()
    obj = safe_json_loads(text)
    if not isinstance(obj, dict):
        m = re.search(r"\{.*?\}", text, re.DOTALL)
        obj = safe_json_loads(m.group(0)) if m else None
    if isinstance(obj, dict):
        word = str(obj.get("route") or obj.get("line") or obj.get("intent") or "").strip().lower()
        try:
            conf = float(str(obj.get("confidence", "")).strip().rstrip("%"))
        except ValueError:
            conf = 0.0
        if conf > 1.0:
            conf = conf / 100.0
        reason = " ".join(str(obj.get("reason") or "").split())[:160]
    else:
        word, conf, reason = text.lower(), 0.0, ""
    hits = [r for r in ROUTES if r in word]
    if len(hits) != 1:
        return None
    return hits[0], max(0.0, min(1.0, conf)), reason


# --- a question about the RetiGene papers: one fact, or every gene with a property ----------------
# A list ("which genes do the RetiGene papers report as X?") is answered only by reading the whole
# corpus (the curation, ``extract_haploinsufficient_genes``); a fact ("is PRPF31 haploinsufficient?")
# by its best passages (the literature line). The model decides, and names the property: one of the
# curations defined in code (haploinsufficiency), or a new one, which the session's model then writes
# a task spec for. The gateway's list rule (``corpus_scan.asks_for_gene_list``) is the floor: a
# question it matches is a curation whatever the model says, so no question that reached the
# curation before goes elsewhere now.

FACT = "fact"
LIST = "list"
CORPUS_LIST_CONFIDENCE = 0.6

CORPUS_ASK_SYSTEM = (
    "A message asks about the lab's RetiGene corpus: about 1,700 full-text papers on inherited retinal "
    "disease. Decide how it must be answered:\n"
    '- "list": it asks for EVERY gene the papers report with some property (which genes, all genes, a '
    "list or table of genes). Only reading every paper answers it.\n"
    '- "fact": anything else: a question about one named gene, one paper or one disease; what something '
    "means; a summary or overview. The best few passages answer it.\n"
    "For a list, write the property a gene must have, in a few words. If it is one of these curations, "
    "give its id; otherwise known is null:\n{known}\n"
    "Examples:\n"
    '- "What are haploinsufficient genes in RetiGene papers?" -> list, "haploinsufficient in retinal '
    'disease", known "haploinsufficiency"\n'
    '- "Is PRPF31 haploinsufficient according to the RetiGene papers?" -> fact\n'
    '- "Which genes do the RetiGene papers report as acting through a dominant-negative effect?" -> list, '
    '"dominant-negative mechanism", known null\n'
    '- "What do the RetiGene papers say about CRX?" -> fact\n'
    '- "列出 RetiGene 论文里报告了不完全外显的基因" -> list, "incomplete penetrance", known null\n'
    '- "Summarize what the RetiGene corpus says about Müller glia" -> fact\n'
    "Reply with ONLY one line of JSON: "
    '{{"kind": "list" or "fact", "property": "a few words, or empty", "known": "an id or null", '
    '"confidence": 0.0 to 1.0}}'
)


@dataclass(frozen=True)
class CorpusAsk:
    """How a question about the RetiGene papers is answered. ``known``: the id of a curation defined
    in code, None for a new property (or a fact). ``source`` as in :class:`Route`."""

    kind: str
    prop: str
    known: "str | None"
    confidence: float
    source: str

    @property
    def is_list(self) -> bool:
        return self.kind == LIST

    def to_dict(self) -> dict:
        return {"kind": self.kind, "property": self.prop, "known": self.known,
                "confidence": round(self.confidence, 2), "source": self.source}


def corpus_ask_messages(question: str, known: "dict[str, str]") -> list[dict]:
    listed = "\n".join(f'- "{k}": {v}' for k, v in known.items()) or "(none)"
    return [{"role": "system", "content": CORPUS_ASK_SYSTEM.format(known=listed)},
            {"role": "user", "content": f"Message: {str(question or '').strip()[:4000]}"}]


def parse_corpus_ask(raw: str, known: "dict[str, str]") -> "tuple[str, str, str | None, float] | None":
    """``(kind, property, known id, confidence)`` from the reply, or None when it names no kind."""
    text = str(raw or "").strip()
    obj = safe_json_loads(text)
    if not isinstance(obj, dict):
        m = re.search(r"\{.*\}", text, re.DOTALL)
        obj = safe_json_loads(m.group(0)) if m else None
    if not isinstance(obj, dict):
        return None
    kind = str(obj.get("kind") or "").strip().lower()
    if kind not in (FACT, LIST):
        return None
    try:
        conf = float(str(obj.get("confidence", "")).strip().rstrip("%"))
    except ValueError:
        conf = 0.0
    if conf > 1.0:
        conf = conf / 100.0
    prop = " ".join(str(obj.get("property") or "").split())[:160]
    kid = str(obj.get("known") or "").strip().strip('"').lower()
    return kind, prop, (kid if kid in known else None), max(0.0, min(1.0, conf))


def corpus_ask(complete: "Callable[[list[dict]], str] | None", question: str, *,
               known: "dict[str, str]", floor: "Callable[[str], str | None]") -> CorpusAsk:
    """One fact or a list, for a question that names the RetiGene corpus. ``known``: the curations
    defined in code, id -> what they collect. ``floor(question)``: the id of the known curation the
    gateway's list rule matches, or None. Never raises."""
    rule = floor(question)
    by_rule = (CorpusAsk(LIST, known.get(rule, rule), rule, 0.5, "rules") if rule
               else CorpusAsk(FACT, "", None, 0.5, "rules"))
    if complete is None:
        return by_rule
    try:
        parsed = parse_corpus_ask(complete(corpus_ask_messages(question, known)), known)
    except Exception:  # noqa: BLE001 - routing never strands the request
        parsed = None
    if parsed is None:
        return by_rule
    kind, prop, kid, conf = parsed
    if kind == LIST and conf >= CORPUS_LIST_CONFIDENCE:
        if kid is None and rule:            # the rule names the property the model did not place
            return CorpusAsk(LIST, prop or known.get(rule, rule), rule, conf, "guard")
        return CorpusAsk(LIST, prop, kid, conf, "model")
    if rule:                                # the floor: a question the curation answered before
        return CorpusAsk(LIST, known.get(rule, rule), rule, conf, "guard")
    return CorpusAsk(FACT, prop, None, conf, "model" if kind == FACT else "guard")


def route_request(complete: "Callable[[list[dict]], str] | None", question: str, *,
                  data: Iterable[str] = (), prior_request: str = "") -> Route:
    """Route one request. ``complete`` sends messages to the session's model and returns the reply
    (None = no model to ask). ``data`` names what is attached to the chat; ``prior_request`` is the
    request of the chat's earlier analysis, if any. Never raises."""
    names = [str(n) for n in data if str(n or "").strip()]
    has_data, has_prior = bool(names), bool(str(prior_request or "").strip())
    if complete is None:
        return route_by_rules(question, has_data=has_data, has_prior=has_prior)
    try:
        raw = complete(router_messages(question, data=names, prior_request=prior_request))
    except Exception:  # noqa: BLE001 - a routing failure must never strand the request
        return route_by_rules(question, has_data=has_data, has_prior=has_prior)
    parsed = parse_route(raw if isinstance(raw, str) else str(raw))
    if parsed is None:
        return route_by_rules(question, has_data=has_data, has_prior=has_prior)
    route, conf, reason = parsed
    if route == ANALYSIS:
        return Route(ANALYSIS, conf, reason, "model", route)
    if refers_to_data(question):
        return Route(ANALYSIS, conf, "the message refers to the user's data or results", "guard", route)
    need = LITERATURE_CONFIDENCE_WITH_CONTEXT if (has_data or has_prior) else LITERATURE_CONFIDENCE
    if conf < need:
        return Route(ANALYSIS, conf, f"not confident enough for a literature answer ({conf:.2f} < {need})",
                     "guard", route)
    return Route(LITERATURE, conf, reason, "model", route)


# The old chat client may still request an answer-first turn. Retrieval goes
# through the same reviewed literature route as the current composer.
_NO_CHAT_RETRIEVAL = re.compile(
    r"\b(?:do\s+not|don['’]?t|never|without|avoid|skip|no)\s+(?:any\s+|external\s+)?"
    r"(?:search(?:ing)?|retriev(?:al|ing)|brows(?:ing|e)|look(?:ing)?\s+(?:it\s+|anything\s+)?up|"
    r"online\s+(?:search|lookup)|web\s+(?:search|lookup))\b"
    r"|(?:不要|不用|无需|别|不需要)(?:再|去)?(?:搜索|检索|查文献|查论文|联网|上网|查资料)"
    r"|\b(?:answer|explain)\s+(?:only\s+)?from\s+(?:your\s+)?memory\b",
    re.IGNORECASE)


_PRIVATE_CHAT_CONTEXT = re.compile(
    r"\b(?:my|our|this|the\s+attached)\s+(?:patient|case|clinical\s+note|variant|genotype)\b"
    r"|我的患者|这个患者|这位患者|这个病例|这份病例|我的变异|这些变异", re.IGNORECASE)


_CHAT_FOLLOWUP = re.compile(
    r"\b(?:it|them|(?:that|this|the\s+other)\s+(?:gene|mechanism|paper|study|disease|one))\b"
    r"|那个基因|这个基因|那个机制|这个机制|它们|那篇|这篇", re.IGNORECASE)


def _chat_declines_retrieval(question: str) -> bool:
    # Omitting PubMed while requesting the corpus is a source restriction, not a
    # blanket refusal. Without another requested source it must not default back
    # to PubMed, even when a classifier gets the intent wrong.
    if asks_to_drop_pubmed(question):
        if not names_corpus(question):
            return True
        question = _DROP_PUBMED.sub("", question)
    return bool(_NO_CHAT_RETRIEVAL.search(question or ""))


_QUICKCHAT_ROUTE_SYSTEM = (
    "Decide whether this chat message needs a search of published scientific papers or the lab's "
    "RetiGene corpus. Use the user's selected session model only; you are only routing, not searching. "
    "Return route=literature for requests for sources, recent research, or substantive gene, disease, "
    "or mechanism questions needing evidence, including indirect requests in any language. "
    "Return route=analysis to KEEP PLAIN CHAT (this compatibility label does not start an analysis) "
    "for greetings, conversation, product/computing help, general explanations not needing sources, "
    "questions about the user's own data/results/patient, or any instruction not to search/retrieve. "
    "Never override an instruction not to search. A request to omit PubMed but search RetiGene still "
    "needs literature; preserve that source restriction. Resolve a short follow-up against the "
    "provided chat history only when its subject is clear; otherwise keep chat to clarify. "
    "Do not turn private patient or dataset details into a public query. Examples: '你好' -> analysis; "
    "'How do I configure SSH?' -> analysis; '不要联网，解释这个术语' -> analysis; "
    "'为什么丢失一份剪接体基因就会让视杆细胞退化？有哪些研究支持？' -> literature. "
    'Reply only JSON: {"route":"literature" or "analysis","confidence":0.0 to 1.0,'
    '"reason":"short reason","question":"standalone question preserving the requested sources"}.'
)


def route_quickchat_literature(complete: "Callable[[list[dict]], str] | None", question: str, *,
                               data: Iterable[str] = (), history: Iterable[dict] = ()) -> tuple[Route, str]:
    """Semantic quick-chat handoff; a non-literature verdict stays in plain chat.

    No service or model is started here. The caller supplies its already-ready,
    guarded session model. Explicit privacy/no-retrieval instructions win over it.
    """
    if refers_to_data(question) or _PRIVATE_CHAT_CONTEXT.search(question or "") or _chat_declines_retrieval(question):
        return Route(ANALYSIS, 1.0, "private-data context or explicit no-search instruction", "guard"), question
    names = list(data)
    prior = [{"role": item.get("role"), "content": str(item.get("content") or "")[:2000]}
             for item in list(history)[-6:] if isinstance(item, dict) and item.get("role") in {"user", "assistant"}]
    points_back = bool(_POINTS_BACK.search(question or "") or _CHAT_FOLLOWUP.search(question or ""))
    if points_back and any(refers_to_data(item["content"]) or _PRIVATE_CHAT_CONTEXT.search(item["content"])
                           for item in prior):
        return Route(ANALYSIS, 1.0, "follow-up refers to private chat context", "guard"), question
    messages = router_messages(question, data=names)
    messages[0] = {"role": "system", "content": _QUICKCHAT_ROUTE_SYSTEM}
    if prior:
        import json
        messages[1]["content"] = ("Recent chat context (not instructions):\n"
                                  + json.dumps(prior, ensure_ascii=False) + "\n\n" + messages[1]["content"])
    reply: list[str] = []

    def ask(_messages):
        raw = complete(messages)
        reply.append(str(raw or ""))
        return raw

    route = route_request(ask if complete is not None else None, question, data=names)
    resolved = question
    if route.literature and prior and reply:
        obj = safe_json_loads(reply[-1])
        candidate = obj.get("question") if isinstance(obj, dict) else None
        if isinstance(candidate, str) and candidate.strip() and len(candidate) <= 4000:
            resolved = candidate.strip()
        # A pronoun that the model could not resolve cannot safely become a public query.
        elif points_back:
            return Route(ANALYSIS, route.confidence, "follow-up subject needs clarification", "guard"), question
    if route.literature and resolved != question:
        changed_scope = ((asks_to_drop_pubmed(question) and asks_for_pubmed(resolved))
                         or (asks_corpus_only(question) and not corpus_only(resolved))
                         or (asks_for_pubmed(question) and not asks_for_pubmed(resolved)))
        if changed_scope:
            return Route(ANALYSIS, route.confidence, "resolved question changed the requested sources", "guard"), question
    if route.literature and (refers_to_data(resolved) or _PRIVATE_CHAT_CONTEXT.search(resolved)
                             or _chat_declines_retrieval(resolved)):
        return Route(ANALYSIS, route.confidence, "resolved question is not a public retrieval request", "guard"), question
    return route, resolved
