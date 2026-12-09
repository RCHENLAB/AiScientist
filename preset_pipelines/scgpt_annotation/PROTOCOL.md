---
name: scgpt_annotation
description: scGPT foundation-model per-cell annotation for a .h5ad — transfers reference cell-type labels + calibrated confidence to every cell, AND independently cross-validates ANY existing celltype/majorclass labels the data already carries. Use for scGPT / .sif / foundation-model annotation, per-cell labelling, OR an independent second-opinion check of a dataset's existing cell-type labels.
tools: mcp_scgpt_annotate, mcp_scgpt_compare, mcp_run_scanpy_qc, mcp_run_clustering, mcp_run_de, run_code
---

# scGPT Per-Cell Annotation & Cross-Validation Protocol

**Purpose.** Take a scRNA-seq `.h5ad` and give **every cell** a cell-type label + calibrated
confidence using a foundation model (**scGPT**), then **independently validate** those labels against
the data's own structure (Leiden clusters + marker genes) and against any cell-type labels the file
already carries. scGPT does **two jobs** here: it **transfers** reference-atlas labels to unlabelled
cells, AND it acts as an **independent second opinion** that **cross-validates** an existing
`celltype`/`majorclass` column. scGPT is a pretrained gene/expression transformer — a *different*
method from naming clusters by their markers — so its labels are a **strong hypothesis to validate,
not ground truth**.

|  |  |
|---|---|
| **Input** | one AnnData `.h5ad` (scRNA-seq query), passed **as-is** — may already carry a `celltype` / `majorclass` label column |
| **Output** | `data/scgpt_predictions.csv` (per-cell label + confidence, **one row per RAW-upload cell, indexed by barcode**) + an independent Leiden clustering + cross-validation tables + figures |
| **Engine** | **scGPT** — a pretrained gene/expression transformer — run via `mcp_scgpt_annotate` as a **short-lived GPU Apptainer batch job** (the scGPT `.sif` image); `mcp_scgpt_compare` checks the labels in a CPU job; the scanpy structure steps (`mcp_run_scanpy_qc` / `mcp_run_clustering` / `mcp_run_de`) run separately |
| **Not for** | marker-based cluster naming *without* a foundation model (use the `celltype_annotation` skill), or any non-`.h5ad` query |

> **How to read the "parameters" in each step.** Two kinds of knob feed this pipeline, and this
> protocol keeps them separate on purpose:
> - **🔬 Agent-chosen (scientific)** — the PI/Scientist adapts these to THIS dataset and you should
>   audit them: the QC thresholds, the clustering settings (neighbors / Leiden resolution / UMAP),
>   which canonical markers to violin, and — the key branch — **whether the data already carries a
>   `celltype`/`majorclass` column** to cross-validate against. The SKILL gives no fixed numbers, so
>   treat each of these as **"(agent-chosen per study)"**.
> - **⚙️ Fixed (infra)** — the gateway/tool injects these; the model never sets them and they don't
>   change the science: the **pretrained scGPT model + its reference-atlas taxonomy / gene vocabulary**,
>   the scGPT `.sif` image, and the GPU batch job. The reference taxonomy **bounds** the label set
>   (a caveat, not a knob — see Grounding).

---

## At a glance — the 6 steps

| # | Step | Tool / skill | 🔬 Key agent-chosen params | Output |
|---|------|--------------|----------------------------|--------|
| 1 | **Annotate every cell (scGPT)** | `mcp_scgpt_annotate` | none — pass the query **as-is** (no pre-norm/HVG) | `data/scgpt_predictions.csv` + UMAP by label and by confidence |
| 2 | **QC the dataset** *(for the independent yardstick, not for scGPT)* | `mcp_run_scanpy_qc` | QC thresholds *(agent-chosen)* | filtered analysis `adata` |
| 3 | **Cluster independently** | `mcp_run_clustering` | neighbors / Leiden resolution / UMAP *(agent-chosen)* | Leiden clusters + UMAP |
| 4 | **Marker genes per cluster** | `mcp_run_de` | DE grouping *(agent-chosen)* | per-cluster markers |
| 5 | **Cross-validate the scGPT labels** ⚑ | `mcp_scgpt_compare` (same `analysis_id`) | reference columns, canonical markers *(agent-chosen)* | confusion tables + agreement + confidence by group + marker dot plot |
| 6 | **Figures** | drawn by steps 1, 3 and 5 | — | UMAPs + heatmap + confidence by group + marker dot plot |

> Plan these as **distinct agenda steps**. Step 1 is the annotation; Steps 2–4 build a **data-driven
> structure that does NOT depend on the scGPT labels**; Steps 5–6 **check** scGPT against that
> structure. **Do NOT normalize / HVG / log1p the data before Step 1** — `mcp_scgpt_annotate` preprocesses
> internally. **Plan no other report-writing step:** a written report is one `write_report` step, last, planned only when the request asks for it.

### The two jobs — transfer AND independent cross-validation (why the extra steps)

scGPT does exactly one thing: give every cell a reference-atlas label + confidence (**Step 1**).
Everything after it exists to **check** that label, not to produce it:
- **Steps 2–4** (QC → Leiden → markers) build structure derived **purely from the data**, independent
  of the scGPT labels — an unbiased yardstick.
- **Step 5** compares the scGPT labels **directly against the existing labels** when the file already
  carries a `celltype`/`majorclass` column, else against Leiden clusters computed on the query — agreement,
  per-group confidence, and the populations where scGPT **disagrees** or is **low-confidence**.
- A **pre-annotated** `.h5ad` does **NOT** disqualify this pipeline — it is *exactly* the
  cross-validation case: scGPT is the independent foundation-model second opinion on those labels.
  Do **not** swap in marker-only naming just because labels already exist.

scGPT is a **different method** from naming clusters by their markers — treat its labels as a strong
hypothesis to validate, never as ground truth.

---

## Step-by-step

<details open>
<summary><b>Step 1 · Annotate every cell with scGPT</b> — the primary per-cell label + confidence</summary>

**What.** Run `mcp_scgpt_annotate` on the loaded `.h5ad`, passed **as-is**. It transfers a reference-atlas
cell-type label + a **data-calibrated confidence** to **EVERY** cell of the RAW upload and writes
`data/scgpt_predictions.csv` — **one row per RAW-upload cell, indexed by the original barcode**
(columns `index`, `predictions`, `confidence`).

**Why.** scGPT is a pretrained gene/expression transformer — a fundamentally different capability from
naming clusters by their markers. It gives **per-cell, reference-consistent** labels (not per-cluster
names) for cells that may be unlabelled, and serves as the independent second opinion on cells that
are already labelled.

**🔬 Agent-chosen:** none for the call itself — **pass the query as-is.** Do **NOT** normalize / HVG /
log1p beforehand: `mcp_scgpt_annotate` preprocesses internally (gene-vocabulary alignment, HVG, log1p) on
the GPU job, and pre-processing it yourself corrupts that alignment.

**What runs** — the tool call (heavy lifting is inside the GPU job, not a shell command you write):
```
mcp_scgpt_annotate( <the loaded .h5ad, passed as-is — no pre-norm / no HVG / no log1p> )
# → data/scgpt_predictions.csv   columns: index (ORIGINAL barcode), predictions, confidence
#   one row per RAW-upload cell (BEFORE any QC filtering in Step 2)
```
Inference runs as a **short-lived GPU Apptainer batch job** (may queue). If scGPT is **not enabled**
(no GPU / image) or errors, the tool reports `not_enabled` / `error` — **say so and fall back to the
marker-based path** (the `celltype_annotation` skill). Do **not** invent labels.

**✅ Verify this step:** `data/scgpt_predictions.csv` exists with **one row per RAW cell** · a label
distribution is reported (from the tool, not fabricated) · the query was **not** pre-normalized/HVG'd
before the call · a `not_enabled` / `error` result is surfaced honestly, not papered over with invented
labels.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 1) + `src/aiscientist/tools/mcp_scgpt_annotate/tool.py`</sub>
</details>

<details>
<summary><b>Step 2 · QC the dataset</b> — for the independent yardstick, <i>not</i> for scGPT</summary>

**What.** Standard per-cell / per-gene QC (`mcp_run_scanpy_qc`): filter low-quality cells and genes to
produce the clean `adata` used by Steps 3–6.

**Why.** This prepares the data for the **INDEPENDENT** structure and figures below — **not** for scGPT
(scGPT did its own internal preprocessing in Step 1 on the raw upload). QC **removes some cells**, so
the QC'd `adata` has **FEWER** cells than the prediction CSV — that mismatch is **expected** and is
exactly why Step 5 must merge by barcode.

**🔬 Agent-chosen:** the QC thresholds (min genes/counts per cell, % mitochondrial, gene prevalence,
etc.) — *(agent-chosen per study)*.

**What runs:**
```
mcp_run_scanpy_qc( <thresholds agent-chosen for this dataset> )   # → a filtered analysis-adata checkpoint
```

**✅ Verify this step:** QC is applied to the **analysis** `adata` only (scGPT's input was the raw
upload) · the cell count **drops** versus the raw upload (this is expected, not a bug) · the thresholds
used are stated.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 2)</sub>
</details>

<details>
<summary><b>Step 3 · Cluster independently</b> — data-driven structure that does not use scGPT labels</summary>

**What.** `mcp_run_clustering`: neighbors → **Leiden** → **UMAP** on the QC'd data.

**Why.** Gives a structure derived **purely from the data**, independent of the scGPT labels, so Step 5
can check scGPT against something it did **not** produce. (If clustering leaned on the scGPT labels the
cross-validation would be circular.)

**🔬 Agent-chosen:** neighbors, Leiden **resolution**, UMAP settings — *(agent-chosen per study)*.

**What runs:**
```
mcp_run_clustering( <neighbors, Leiden resolution, UMAP — agent-chosen> )   # → Leiden clusters + UMAP embedding
```

**✅ Verify this step:** clustering used the **data**, not the scGPT labels · Leiden clusters + a UMAP
exist for the QC'd cells.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 3)</sub>
</details>

<details>
<summary><b>Step 4 · Marker genes per cluster</b> — read the clusters' biology from the data</summary>

**What.** `mcp_run_de`: differential expression **per Leiden cluster** to surface each cluster's marker
genes.

**Why.** So the clusters' biology can be read **directly from the data** — which cluster is which cell
type by its own markers. This is the biological anchor the scGPT labels are checked against in Step 5
(and the source of the canonical markers violined in Step 6).

**🔬 Agent-chosen:** the DE grouping / method parameters — *(agent-chosen per study)*.

**What runs:**
```
mcp_run_de( <group by Leiden cluster — params agent-chosen> )   # → per-cluster marker genes
```

**✅ Verify this step:** markers are computed **per Leiden cluster** · marker calls come from the tool
output, not fabricated.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 4)</sub>
</details>

<details>
<summary><b>Step 5 · Cross-validate the scGPT labels</b> — the core check ⚑ <i>merge by barcode</i></summary>

**What.** `mcp_scgpt_compare` with the `analysis_id` of Step 1 (a CPU job) compares the scGPT per-cell
labels with, **for each reference column**: the `celltype`/`majorclass` column(s) the file carries (named
in `reference`), or — when it carries none — **Leiden clusters computed on the query**. For each it writes a
**confusion table** (reference × scGPT label) and a heatmap, and returns the agreement (majority
agreement, adjusted Rand index, normalised mutual information), each group's **top label, purity and
median confidence**, and the groups below 50% purity. It also draws the reference and the labels side by
side on the same UMAP, the **confidence by reference group**, and a **dot plot of marker genes** by
predicted label: the canonical markers passed in `markers`, or the top genes of each reference group.

**Why / ⚑ honesty.** **The two cell sets DIFFER.** scGPT labelled **every RAW cell** (Step 1); QC
dropped some (Step 2). `mcp_scgpt_compare` joins the predictions to the query **by barcode** itself.
Comparing with the Step-3 Leiden clusters of the QC'd `adata` needs `run_code` (the
`crossvalidate_scgpt_vs_leiden` template); there, **merge by barcode, never by row position**: a
positional merge raises a pandas alignment error and the step fails.

**🔬 Agent-chosen:** the reference column(s), and the canonical markers of the expected types.

**What runs:**
```
mcp_scgpt_compare(analysis_id=<Step 1's>, reference=["majorclass"],
                  markers={"Rod": ["RHO", "GNAT1"], "Muller glia": ["RLBP1", "GLUL"], ...})
# → tables/scgpt_vs_<column>_confusion.csv, figures/scgpt_vs_<column>_heatmap.png,
#   figures/scgpt_umap_vs_<column>.png, figures/scgpt_confidence_by_<column>.png,
#   figures/scgpt_marker_dotplot.png, tables/scgpt_comparison.json
```

**✅ Verify this step:** an existing `celltype`/`majorclass` column, if present, is compared **directly** —
not ignored · low-agreement groups and low-confidence labels are **named** · a reference coarser than
the model's labels (major classes against subtypes) is read row by row in the heatmap, not by purity
alone.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 5 + ⚑ callout) + the `scgpt-annotation` MCP server's comparison tool (`mcp_scgpt_compare`)</sub>
</details>

<details>
<summary><b>Step 6 · Figures</b> — make the agreement (and the disagreement) visible</summary>

**What.** The figures come with the steps that compute them: the **UMAP coloured by scGPT label** and
**by confidence** with Step 1, the **UMAP by Leiden cluster** with Step 3, and the heatmap, the side-by-side
UMAP, the **confidence by reference group** and the **marker dot plot** with Step 5.

**Why.** Lets a reader see the agreement at a glance (do the scGPT labels tile the reference groups
cleanly?), where confidence is low, and whether the predicted types' **canonical markers actually
express** — a direct data check on the labels.

**✅ Verify this step:** the UMAPs, the heatmap, the confidence by group and the marker dot plot are
present · the markers shown are the **canonical markers for the PREDICTED types** when they were passed.

<sub>Source: `preset_pipelines/scgpt_annotation/SKILL.md` (step 6)</sub>
</details>

---

## Grounding & honesty (applies to every step)

Report **ONLY** cell types, gene names, confidences and numbers that the tools actually returned —
never fabricate them. State the label-transfer caveats honestly: the taxonomy is
**reference-bounded** (scGPT can only emit labels its reference atlas contains), there is **no
fine-tuning** on this query, and **query-vs-reference differences** shift calibration. Treat scGPT
labels as a **strong hypothesis to validate**, not ground truth, and read them **together** with the
independent Leiden structure and (when present) the existing `celltype`/`majorclass` labels. If
`mcp_scgpt_annotate` is **not enabled** (no GPU / image) or errors, **say so and fall back to the
marker-based path** (the `celltype_annotation` skill) rather than inventing labels. **Plan no other report-writing step:**
a written report is one `write_report` step, last, planned only when the request asks for it.

## Method provenance

**scGPT** pretrained gene/expression transformer — Route C: a short-lived `gpu:1` **Apptainer batch
job** on HPC3, orchestrated by `gateway/scgpt_job`, with `scgpt`/`torch` living only in the image ·
**scanpy** QC / neighbors–Leiden–UMAP / DE for the independent, data-driven structure · **barcode-safe
cross-validation** with `mcp_scgpt_compare` (the method of the `crossvalidate_scgpt_vs_leiden` skill). Deployment details:
[`deploy/scgpt/README.md`](../../deploy/scgpt/README.md).

<sub>This protocol's tool-call and merge excerpts are drawn from the cited SKILL and source files —
regenerate to keep them faithful to what runs.</sub>
