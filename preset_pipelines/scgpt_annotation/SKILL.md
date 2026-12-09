---
name: scgpt_annotation
description: scGPT foundation-model per-cell annotation for a .h5ad — transfers reference cell-type labels + calibrated confidence to every cell, AND independently cross-validates ANY existing celltype/majorclass labels the data already carries. Use for scGPT / .sif / foundation-model annotation, per-cell labelling, OR an independent second-opinion check of a dataset's existing cell-type labels.
tools: mcp_scgpt_annotate, mcp_scgpt_compare, mcp_run_scanpy_qc, mcp_run_cellqc, mcp_run_clustering, mcp_run_de, mcp_run_enrichment, mcp_literature_search, run_code
data_type: scrna
outputs:
  - path: data/scgpt_predictions.csv
    kind: table
    tool: mcp_scgpt_annotate
    description: The scGPT cell-type label and confidence for every cell of the uploaded matrix, indexed by the original cell barcode.
    required: true
  - path: figures/scgpt_umap_labels.png
    kind: figure
    tool: mcp_scgpt_annotate
    description: UMAP of the cells coloured by scGPT predicted label, on the query's own UMAP or one computed from its counts.
    required: true
  - path: figures/scgpt_umap_confidence.png
    kind: figure
    tool: mcp_scgpt_annotate
    description: The same UMAP coloured by each cell's scGPT confidence.
    required: false
  - path: tables/scgpt_vs_*_confusion.csv
    kind: table
    tool: mcp_scgpt_compare
    description: Cells of each reference group (an existing label column or Leiden clusters) by scGPT predicted label.
    required: true
  - path: figures/scgpt_marker_dotplot.png
    kind: figure
    tool: mcp_scgpt_compare
    description: Dot plot of marker genes across the scGPT predicted labels.
    required: false
  - path: figures/umap_clusters.png
    kind: figure
    tool: mcp_run_clustering
    description: UMAP of the cells coloured by Leiden cluster.
    required: true
  - path: tables/de_*_all.csv
    kind: table
    tool: mcp_run_de
    description: Combined differential-expression table, one row per gene and group with log2 fold change, p-value, adjusted p-value and score. Markers list the top genes per group; a contrast lists the genes that pass the adjusted-p and log2 fold-change gates.
    required: true
  - path: figures/volcano_*.png
    kind: figure
    tool: mcp_run_de
    description: Volcano plot per compared group or cell type, drawn only for a contrast against a reference level.
    required: false
  - path: figures/dotplot__markers.png
    kind: figure
    tool: mcp_run_de
    description: Dot plot of the top marker genes of each group, drawn only for one-vs-rest markers.
    required: false
  - path: tables/enrichment_*.csv
    kind: table
    tool: mcp_run_enrichment
    description: Over-representation results per group, split into up- and down-regulated halves for a contrast, with term, gene-set library, adjusted p-value, combined score and overlap.
    required: true
---

Rigorous scGPT foundation-model annotation protocol. scGPT is a pretrained gene/expression
transformer — a DIFFERENT method from naming clusters by their markers — so treat its labels as a
strong hypothesis to validate, not ground truth.

**WHEN TO USE this skill — pick it whenever ANY of these holds:**
- The query is an AnnData `.h5ad` and the ask involves scGPT, a `.sif`/foundation model, per-cell
  cell-type annotation, or label transfer from a reference atlas.
- Per-cell labels + calibrated confidence for EVERY cell are wanted (not just per-cluster names).
- **The dataset ALREADY carries a `celltype` / `majorclass` / predicted-label column.** Existing
  labels do NOT disqualify this skill — they make it a CROSS-VALIDATION task. scGPT is the
  independent foundation-model second opinion on those labels: agreement rate, per-cell confidence,
  and the cells/populations where scGPT DISAGREES or is low-confidence. Reusing the existing labels
  and merely naming them by markers CANNOT provide this. Do NOT skip scGPT just because labels
  exist — a pre-annotated `.h5ad` is exactly the cross-validation case this skill exists for.

**When NOT to use:** the dataset is not an `.h5ad` query, or the user explicitly wants marker-based
naming without a foundation model (use the `celltype_annotation` skill instead).

Adapt parameters to THIS dataset; plan ordered steps that:
1. Run `mcp_scgpt_annotate` for a per-cell label + confidence for EVERY cell (the primary annotation). It preprocesses internally (gene-vocabulary alignment, HVG, log1p) on a GPU batch job, so do NOT normalize/HVG the data yourself beforehand — pass the query as-is. It writes `data/scgpt_predictions.csv` — **one row per RAW-upload cell, indexed by the original cell barcode** (columns `index, predictions, confidence`).
1b. **Establish what the matrix IS, and the rules** (`run_code`) — read-only, and before the QC
   step below. scGPT (step 1) preprocesses internally from the raw upload, so this audits the
   object for everything AFTER it. Two outputs, written as tables the later steps read back:
   * *Provenance.* **Not for a 10x Cell Ranger input whose data profile already rules on it**
     (its `.h5` matrices were read at upload: integer UMI counts, checked against Cell Ranger's
     `metrics_summary.csv`). Cite that ruling; do NOT plan a `run_code` step to re-derive it, and
     write the decision rule below into the plan's first step instead. Otherwise: inspect `X`,
     `.raw`, `layers`, value ranges, sparsity and integer-ness, and check whether matrix-derived
     totals reproduce any stored `nCount`/`nFeature` fields. A
     published object often arrives already normalized and log1p'd: normalizing it again has NO
     symptom — every tool succeeds, every figure renders, and every number after it is wrong. So
     rule from the NUMBERS, and say which way you ruled:
     - **Counts.** Every value non-negative and integer-valued to tolerance, the row sums
       reproduce a stored total-count field (`nCount_RNA`, `total_counts`), the per-row non-zero
       counts reproduce the stored detected-feature field, and no `layers`/`.raw` entry carries a
       different scale. **That is sufficient — proceed.** An empty `uns` and a missing
       transformation history are a LIMITATION TO REPORT, not a stop condition: a matrix that
       reproduces its own stored QC fields exactly is not made unusable by the absence of a
       written record, and stopping there forfeits the whole quantitative analysis over a
       provenance note.
     - **Not counts.** Any negative or non-integer value, row sums that do not reproduce the
       stored totals, or a differently-scaled representation present. Then say so and drop the
       count-dependent steps — never recover counts by exponentiating, rounding, or renaming.
     State which representation supports which operation and which ruling you applied. `mcp_scgpt_annotate`
     preprocesses the raw upload itself, so the first ruling is what lets it run at all.
   * *The decision rule.* Name the minimum support per label (cells per group), the confidence
     handling, and the crosswalk rule for comparing a reference taxonomy against the existing
     labels — and write them down NOW, before any agreement percentage is visible. An agreement
     threshold chosen after seeing the confusion table is not a threshold. Say what happens when
     a gate fails: the comparison is marked unsupported, not relaxed until it passes.
2. QC the dataset (`mcp_run_scanpy_qc` for one matrix; `mcp_run_cellqc` INSTEAD when the data profile says the input is a folder of 10x Cell Ranger outputs (raw + filtered matrices): it corrects ambient RNA, removes doublets and writes the same normalised checkpoint) — this prepares the data for the INDEPENDENT structure/figures below, not for scGPT.
3. Cluster independently (`mcp_run_clustering`): neighbors -> Leiden -> UMAP, giving data-driven structure that does NOT depend on the scGPT labels.
4. Find marker genes per cluster (`mcp_run_de`) so the clusters' biology can be read directly from the data.
5. CROSS-VALIDATE the scGPT per-cell labels with `mcp_scgpt_compare`, same `analysis_id` as step 1 (a CPU job; it joins the predictions to the query by BARCODE itself). Name the query's existing `celltype`/`majorclass` column(s) in `reference` when the data carries them; without one it compares against Leiden clusters it computes on the query. For each reference it returns the confusion table, agreement (majority agreement, adjusted Rand index, NMI), each group's top scGPT label, purity and median confidence, and the groups below 50% purity. Pass the canonical markers of the expected types in `markers` to get them by predicted label; otherwise it takes the top genes of each reference group. Comparing the labels with the step-3 Leiden clusters of the QC'd data needs `run_code` (adapt the template `crossvalidate_scgpt_vs_leiden.py`, which merges by barcode, see the ⚑ callout): plan it only where `run_code` is enabled.
6. Figures: the UMAP coloured by scGPT label and by confidence come with step 1; step 5 draws the reference-by-label heatmap, the reference and the labels side by side on the same UMAP, the confidence by reference group and the marker dot plot; step 3 draws the UMAP by Leiden cluster. Plan no separate figure step for these.
7. **GROUND THE BIOLOGY — this is what the write-up is allowed to draw on.**
   `mcp_run_enrichment` over the step-4 cluster markers (and over any condition contrast the study
   carries). The report writer may name ONLY pathways, enrichment terms and citations that appear
   in an ACCEPTED step result — so with no enrichment step the report cannot name a single pathway.
   `mcp_literature_search` on the cell types and genes the analysis surfaced is OPTIONAL, and its own step: plan it ONLY when the user asks for literature, references or citations; otherwise leave it out and offer it as a follow-up.
   A run without it has no reference list, and its report says so. Annotation is not by itself a
   finding: state what the labels and their disagreements MEAN for the question that was asked.
8. Do NOT plan a report-WRITING or rendering step of your own — a written report is one `write_report` step, last, planned only when the request asks for it.
   That is about writing it, NOT about interpreting: step 7 is still required.

**⚑ THE CELL SETS DIFFER — always merge by barcode.** scGPT labels EVERY cell of the RAW upload
(step 1); QC (step 2) filters some out, so the QC'd / clustered `adata` has FEWER cells than the
prediction CSV (e.g. 11,977 predictions vs 11,970 QC'd cells). Merge scGPT predictions into the
analyzed `adata` by cell BARCODE — `pred = pd.read_csv(".../scgpt_predictions.csv").set_index("index");
adata.obs["scgpt_pred"] = pred["predictions"].reindex(adata.obs_names)` (confidence likewise), or the
`adata.obs_names.intersection(pred.index)` form the template uses. **NEVER assign a length-11977
column onto an 11970-cell `adata` or merge by row position** — the N-vs-M mismatch raises a pandas
alignment error and the whole cross-validation step fails (this is the single most common way this
skill's runs stall). The same barcode alignment applies to the Leiden AND the majorclass/celltype
comparison.

**Pathway analysis: use `mcp_run_enrichment` / `mcp_run_gsea_prerank` when the design supports them, and
when it does not, still take the gene sets from disk.** Both tools read `.gmt` libraries that are
configured by the operator under `SCRNA_GENESETS_DIR` — for example GO_Biological_Process_2023,
Reactome_2022 and MSigDB_Hallmark_2020 — offline, no download, no network. Confirm the required
local GMT files are available; report a missing library without inventing results or downloading it. But both also
consume `mcp_run_de`'s output table and return ORA/GSEA p-values and FDR. A design with no biological
replication forbids exactly those p-values and therefore often skips `mcp_run_de` entirely, which
leaves both tools unusable through no fault of the plan. That is NOT a reason to go to the network:
run 3c5fbc8608a7 hand-rolled a p-value-free pathway score, went looking for a collection to fetch,
hit the confirmation guarding downloads from non-allowlisted hosts, was declined, and recorded
`"collection_status": "no verified authorized species-compatible collection"` — with three verified
libraries sitting in the directory the tools read. When you compute a pathway summary yourself,
read the `.gmt` files from that same local directory and say in the step that you did.

**Confidence is not calibration, and agreement is not accuracy.** A returned confidence is
calibrated only where independent, donor- or study-separated evaluation on a comparable query
says so; without that, use the scores to RANK cells for review, never as an error probability, and
never equate scores from two different models. Agreement with the existing labels measures
concordance between two annotation systems — neither of which is ground truth — so a high number
is not validation of either. Report the populations where they disagree; that is the finding.

State the label-transfer caveats honestly (reference-bounded taxonomy, no fine-tuning, query-vs-
reference differences). Do not fabricate cell types, gene names, confidences, or numbers a tool did
not return. If `mcp_scgpt_annotate` is not enabled (no GPU/image) or errors, say so and fall back to the
marker-based path (see the `celltype_annotation` skill) rather than inventing labels.
