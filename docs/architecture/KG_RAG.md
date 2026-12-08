# RetiGene KG-RAG: how a question about the RetiGene papers is answered

The lab's RetiGene resources reach the agent through one MCP server, `retigene-rag` (lijinbio/aiscientist-mcp),
pinned in `src/aiscientist/agents/mcp_catalog/mcp_servers.json` and run by `agents/retigene.py` in its image on
HPC3, with the RetiGene index bound read-only (`AISCIENTIST_RETIGENE_INDEX`). It holds two sources:

- **The knowledge graph (KG): RetiGene's gene table.** One curated record per gene: status, inheritance per
  phenotype, diseases, key papers. Read by `get_gene` and `find_genes`, exact, with no model call.
- **The corpus (RAG): the RetiGene papers.** Every sentence and every passage of the papers, with PMID and page.
  Read by `search_sentences` (keywords), `search_passages` (meaning), `read_passage` (the passage around a
  sentence) and the curation (`submit_curation`).

## Which tools a question gets

The gateway gives a question to `retigene-rag` (`gateway/app.py`, `_retigene_route`) when the session is
offered its tools, and the planner plans the steps:

| The question | The steps |
| --- | --- |
| What the gene table holds ("Which genes cause LCA?") | `get_gene` / `find_genes` |
| What the papers say about a gene or a disease | `search_sentences` / `search_passages`, then `read_passage`; each claim quoted with PMID and page |
| Every gene the papers report as haploinsufficient | `submit_curation`, then `verify_genes` and `record_verdicts`, then `get_genes` (`get_evidence`, `evaluate` and `write_report` when asked) |

## A gene-list question: a fixed pipeline, then the agent's own reading

A gene-list question is answered in two parts. `submit_curation` runs a fixed pipeline over the whole corpus;
its prompts go back to the gateway and are answered by the session's own model (`gateway/mcp_model_relay.py`).
Then the agent reads each gene the pipeline graded A in its paper and records a verdict.

![The flow of a RetiGene gene-list question](kg_rag_flow.svg)

1. **Keyword scan.** Every sentence with dosage wording (haploinsufficiency, one functional copy, reduced
   dosage, four reworded phrases, and the terms the planner adds) is read and filed under the genes it names, or
   under a neighbouring sentence's gene when it names none. On the lab's index: 505 sentences, 257 genes.
2. **Check model, twice.** Each sentence, with the sentence before and after it, is read twice for a dosage
   claim, a hedge, the mechanism and the phenotype.
3. **Review model.** Each gene is graded A (stated haploinsufficient for an eye disease), B (hedged or
   contested) or N from its checked sentences. Code then holds the grade to the rules: a quote must be found in
   the sentence, and an A needs a sentence that names the gene (or stands in a paper whose title names it).
4. **The gene table.** A gene whose RetiGene record is autosomal recessive only, or discarded, is graded B, with
   the record as the reason.
5. **Source check.** The review model reads each A's claim inside its passage (four sentences either side)
   beside the corpus' statements of the gene's inheritance (recessive and dominant wording, counted and
   sampled). Two readings; the A becomes B only when both find the claim contested or not stated for the gene.
   Unaffected carriers in a family where other carriers have the disease do not count against it: that is
   incomplete penetrance.
6. **The agent reads the A genes.** `verify_genes` gives, a page at a time, each A gene's claim (the whole
   sentence) in its passage, the ids of its other claim sentences, RetiGene's record, the counter-evidence and
   the curation's reading. In the same step, after the last page and with the pages still in front of it, one
   `record_verdicts` keeps a verdict per gene: confirmed, B or N, each resting on a sentence the agent quotes.
   The server checks the quote verbatim, refuses a verdict that would raise a grade, and takes a verdict only
   on a gene `verify_genes` has shown. A gene that already has a verdict is listed as one line, so a step done
   again reads only the genes it has not judged. A step sent back is told where to go on: at the first gene
   without a verdict, or, when every gene has one, only at the genes the reviewer names; when the earlier
   attempt ended before recording, the retry records every two or three pages. These calls read the corpus through a look-up the server keeps
   in the user's tool cache (built with the curation), not by loading it: a few seconds each.

`get_genes` returns the table with the grade after the agent's reading (`final_grade`); an A gene the agent did
not read is marked `unverified`. A curation with the same terms, rules, models, index and gene table is kept
and reused; the verdicts are kept beside it (`verdicts.json`).

## What it does not do

- **Counter-evidence is inheritance wording only.** Recessive and dominant statements naming the gene, or in
  papers whose title names it. Other disagreement between papers (a failed replication, another mechanism) is
  found only if the agent searches for it.
- **Without the gene table, RetiGene's own verdict is missing.** A gene RetiGene discarded but a paper calls
  haploinsufficient stays A.
- **Nothing fails on an extra A.** `evaluate` checks the 24-gene curator reference: all 15 A genes found, the
  7 B genes and 2 N genes not graded A. A gene graded A outside the reference is listed, not failed.
- **The agent's verdicts are a model's judgement.** A borderline gene (a hedged sentence beside a plain
  claim) can be confirmed in one run and taken to B in another.
