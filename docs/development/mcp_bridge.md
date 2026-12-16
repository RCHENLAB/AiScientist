# Pinned MCP client bridge

`agents/mcp_bridge.py` registers tools from reviewed MCP `tools/list` snapshots and
calls them through the server image's `aiscientist-mcp` CLI. The gateway needs no
MCP or analysis packages. Registration reads local configuration and schemas; it
does not start a server, discover tools over the network, or download a catalog.

This client bridge implements the transport for [issue #94](https://github.com/RCHENLAB/AiScientist/issues/94).
The default registry includes Atlas and the seven released analysis servers below.
Registration still requires the matching installed skill and an appropriate executor.
CPU, GPU and `inprocess` declarations
use the pinned image executor and the skill's policy; `AISCI_EXECUTOR=inline` makes
the server finish in that allocation. This does not import server code on the
gateway or start nested Slurm jobs. Model-backed tools use the selected session's
model through trusted runtime settings and the guarded relay described below.
The server transport is stdio; authenticated remote MCP HTTP is not implemented.

| Server | Package version | Replaced scientific tools |
| --- | --- | ---: |
| `scrna-analysis` | `0.0.6` | 11 |
| `cellqc` | `0.0.7` | 1 |
| `literature` | `0.0.4` | 4 |
| `variant-annotation` | `0.0.3` | 1 |
| `phenotype-diagnosis` | `0.0.4` | 3 |
| `scgpt-annotation` | `0.0.4` | 1 |
| `data-utilities` | `0.0.2` | 2 |

The seven releases are published in `lijinbio/aiscientist-mcp` and paired with
`lijinbio/aiscientist-skills` `v0.2.20`. The registry records the exact OCI digest,
schema checksum and resource policy for every server; version tags alone are
never executed. A new pin
requires reviewing the published assets and updating the server registry and the
skills release together.

## Registry and tool schemas

`src/aiscientist/agents/mcp_catalog/mcp_servers.json` is the default registry. It and its snapshots ship as Python package data, so
non-editable wheel and Docker installs use the same reviewed defaults as a source
checkout. The base package declares `jsonschema`; no gateway extra is needed to
load the catalog or System overview. The registry is loaded once per version of its file.
A registry that cannot be used (invalid, unreadable, or without `jsonschema`) leaves the MCP
tools out and is logged; runs, the System page and every other tool are unaffected, and Atlas's
shell entry point stays closed. A deployment can set
`AISCIENTIST_MCP_CONFIG` to another local registry. Its top-level fields are
`schema_version: 1` and `servers`, an array of server records:

| Field | Contract |
| --- | --- |
| `name` | Unique server identifier. |
| `version` | Fixed package version, such as `0.0.3`; moving version labels are refused. |
| `release_tag` | Must equal `<name>-v<version>`. |
| `image` | A `docker://` image reference with a full SHA-256 digest. Tags alone are refused. |
| `entrypoint` | A single executable name, such as `atlas-expression-exploration-mcp`; no shell command or arguments. |
| `skill` | Installed, allowed skill that supplies the existing environment and access policy. One server per skill binding. |
| `runs_on` | `hpc:<name>` and `inprocess` use the contained CPU image runner; `gpu:scgpt` selects its configured GPU allocation. The model cannot select a partition or account. |
| `tools_file` | Relative path to a tool snapshot confined to the registry directory. |
| `tools_sha256` | SHA-256 of the exact snapshot bytes, checked before registration. |
| `adapter` | `json` by default; `atlas-expression` is required for Atlas, `retigene` for retigene-rag, and `analysis` for the seven known analysis servers. |
| `prefix` | Optional prefix added to planner tool names; the original name is sent to MCP. Default: empty. |
| `aliases` | Optional original-name to planner-name mapping, applied before `prefix`. Wire names and resource keys remain unchanged. |
| `timeout` | Optional CLI call timeout in seconds, from 1 to 86400. Default: 15000. |
| `settings_env` | Optional list of approved nonsecret deployment environment names for an analysis server. Values come from the gateway deployment, never from model arguments or registry values. |
| `resources` | Optional mapping from original tool name to `[cpus, mem_gb, time_limit]`. Omitted tools inherit the skill's resources. |
| `gpu_tools` | Optional list of the original tool names of a `gpu:scgpt` server that run on its GPU; its other tools run in a CPU job. Omitted: every tool of the server gets the GPU. |
| `report` | Optional original name of the server's tool that writes the report of its results in a fixed format. When a written report is wanted, the plan's report step for this server's skill calls it, and the gateway renders what it wrote instead of a model-written manuscript. |
| `lookups` | Optional list of the server's original tool names that only read: no job that writes the server's state, no model call on the user's account. The experts of a design or interpretation meeting may call them, beside `inspect_dataset`, the run's file lookups (`read_text`, `list_dir`, `find_files`, `stat_path`) and the literature tools; a server's other tools are never offered in a meeting. The report tool cannot be one. |
| `outputs` | Optional standard outputs of the skill: `{"after": <tool>, "steps": {<tool>: <step title>}, "at": "last" \| "next", "with": {<step tool>: [<tool>, ...]}, "turns": <n>}`, original names. A plan for a new request that runs `after` gets one step for each listed tool it does not already plan, after the server's other steps and before the report (`at: "next"`: right after the `after` step, before any step that reads its result), unless the user's limit rules it out; the server note tells the planner the same. A tool under `with` runs in that output's step: a step of its own that runs only it is merged into the output's step. `turns` (at most 24, only with `with`) is the Scientist's turns for a step that runs one of these tools. A later message of a chat, and a plan that only reads an earlier result, get none. The report tool cannot be one. |

Each snapshot is a JSON array of `{name, description, inputSchema}` objects.
Schemas must describe objects and pass JSON Schema Draft 2020-12 validation.
References must be local fragments; schema loading cannot resolve network or
filesystem references. Duplicate server names, skill bindings and planner names
are rejected. A server whose planner names collide with existing planner tools is
left out of the catalog and logged. The gateway plan
step `write_report` is reserved; a server with that wire name must use an alias
or prefix. MCP tool-to-skill bindings also supply the installed skill's
`exploration` and `writes-report` declarations to the planner.

The model gets the short part of each catalog description: scrna-analysis and literature
append the tool's documentation page after a `# <tool name>` heading, and that page is not
sent on every turn. The full reviewed description stays on the tool, and `read_tool_source`
returns it for an MCP tool, unchanged from the snapshot. A few rules that a correct call needs
but only the page states are copied word for word into the short part
(`agents/mcp_descriptions.py`, `CARRIED`). The domain adapter's note, which holds for every
tool of its server, is stated once in the Scientist's system prompt and once in the
planner's tool list, never in each tool's description. Each distinct note appears once,
with the servers it covers. `scripts/tool_definition_sizes.py` prints what one turn and
the planner list spend on tool definitions, counting the skills `run_in_environment` lists
as the pinned skills release has them (each without its image digest);
`tests/test_tool_definition_budget.py` holds them under 95,000 and 45,000 characters with
model-written code off (the default), and one turn under 95,000 with it on.

The planner gets a copy of the original input schema. The generic bridge preserves its
semantics, including `dependentSchemas`, branches and permissive additional properties. Atlas retains its existing domain restriction
on unknown arguments; analysis adapters also reject unknown arguments. Calls are validated against the complete schema before
scheduling, including required arguments and types.

The planner's parameter list is the schema's top-level `properties`. Plan settings
fix part of a future call, so each setting is checked on its own
(`agents/tool_schema.py`): its value against its property's schema (or a matching
`patternProperties` or `additionalProperties` schema), with local `$defs` references,
and its name against the declared properties when `additionalProperties` is `false`.
Supplied nested objects and arrays are complete values. Rules that relate several
arguments (`required`, `dependentRequired`, `dependentSchemas`, a root `if`/`then`,
`allOf`, `anyOf` or `oneOf`) are not checked at plan time: execution always validates
the full call with the original schema before a job is scheduled.
MCP plan settings retain their JSON types; unquoted call-syntax JSON literals and
the Python scalar spellings `True`, `False`, and `None` are parsed without evaluating
code. Non-MCP tools keep their existing plan coercion and
validation behavior. Tool names with hyphens or a leading underscore work in plan
classification, call syntax, edits and scope matching. Arguments
must also serialize as strict JSON, so NaN and Infinity are rejected. Tool names,
descriptions and results do not select executables, images, resources, imports or
access policy. There is no automatic registration of a server's other tools or
execution of its instructions.

## Routing a request to a paired skill

Before the plan is drafted the PI's router picks one protocol. Its candidates are the preset
pipelines and each paired skill that no preset covers: a skill whose server has no tool named by a
preset pipeline, at least one tool usable in the session, and a dataset the server accepts (the
Atlas server: a listed atlas or a shared dataset's file). The candidate's line is the skill's
description; its guidance to the PI names the server's tools and tells it to plan with them, not
with code. `agents/mcp_skill_routes.py`; with the pinned registry these are the Atlas, RetiGene and
data-utilities skills.

## Execution and results

Registration requires both an image runner and an allowed, installed skill whose
image string exactly matches the registry's digest-pinned image. A mismatch disables
that server and logs the reason. `run_in_environment` checks the binding again at
call time after refreshing skills. Direct model calls to `run_in_environment` for
a registry-bound skill are refused and directed to its typed MCP tools.
Atlas's direct shell entry remains forbidden even if a custom registry omits
Atlas. Its server and skill binding must use the Atlas adapter, so configuration
cannot replace its dataset checks with the generic JSON adapter. The same holds for
retigene-rag and its skill `query-retigene-papers-with-aiscientist-mcp`, which must
use the `retigene` adapter.

The bridge constructs the command from trusted configuration and shell-quotes the
tool's JSON arguments. The existing executor owns the allocation, image
provisioning, dataset mounts, artifact transfer and the skill's declared network,
secret and other access restrictions. The bridge does not add gateway fallback or
permit the model to override job resources.

Inside the container, `AISCI_DATA_DIR=$AISCIENTIST_ENV_DIR` preserves server state
across this run's calls. `AISCI_EXECUTOR=inline` forces any job submitted by the
server to finish in the outer allocation. The bridge does not launch another
Slurm scheduler or configure `AISCI_SLURM`/`AISCI_JOB_PREFIX` inside that container.

The released common CLI starts the configured server over stdio and calls one
tool. An MCP tool error produces a nonzero CLI exit, which the executor reports
as an error. Successful output may be a structured JSON object or text blocks;
JSON text is decoded only when it represents an object; scalar, array and plain
text remain the original ordered content blocks. Malformed
responses fail instead of being reported as success.

The default JSON adapter keeps server data under `result`, separate from execution
status, artifact metadata and provenance. It writes the full result to
`artifacts/mcp/<server>/<tool>.json`, replacing that tool's prior result in the run.
A result exceeding 14,000 serialized characters is replaced in the transport
response by `response_omitted` and `full_result`. Arbitrary file paths returned by
a server are not followed or copied by this adapter. Servers with other
deliverables need an application-owned adapter. Such an adapter may also bind
folders the deployment names read-only into the job, and run something for the
job's duration; the model can set neither.

## retigene-rag

The `retigene` adapter (`agents/retigene.py`) serves the RetiGene gene table lookups and the
RetiGene papers' search and curation tools. The registry pins retigene-rag 0.0.12; the server registers once the installed skills
release holds its skill with the same image digest.

- **Index.** `AISCIENTIST_RETIGENE_INDEX` names the index's HPC3 folder
  (`mechanism_cache/sentences.jsonl`, `chunks.jsonl`, `chunk_vecs.npy`, `manifest.csv`,
  `hgnc_complete_set.txt`). It is bound read-only into every call's job. Without it,
  the tools are not offered.
- **Route.** A question for the gene table ("Which genes does RetiGene list with autosomal
  dominant inheritance?", "What does the RetiGene gene table record about USH2A?") goes to the
  analysis planner, which is offered the lookups, and not to the two lines about the papers
  (`request_router.asks_gene_table`, `_gene_table_question`). A question that names the papers
  keeps going to the corpus search or the curation.
- **Answer.** A run that only did these lookups is answered with the lookup step's own answer:
  no claim audit, no writer and no lessons update (`scope.lookup_only_run`). A written report
  asked for is still written.
- **Gene table.** `get_gene` and `find_genes` read a RetiGene release,
  `gene_table/Full_gene_table_v<version>.tsv` in the index folder (the highest version when
  there are several). Every answer names the release. Without the file the two tools say so
  and the others work. `get_gene` also takes an HGNC previous symbol or alias, and checks the
  inheritance and phenotypes the model is about to state (`check.differs`). A search with `gene`
  returns the table's record of that gene (`gene_facts`) beside the text, and each `get_genes`
  row its RetiGene status (`retigene`, `table_note`). The HGNC names come from the index's
  `hgnc_complete_set.txt`; nothing is downloaded.
- **Model.** `submit_curation` reads with the session's own model. The job writes each
  prompt to a folder under the run's work directory (`RETIGENE_PROVIDER=relay`). For the
  job's duration, the gateway answers each prompt with the session's lab-role completion,
  role `curation` (`gateway/mcp_model_relay.py`). That covers the user's API key, the lab's
  shared model and the session's GPU. Each call is recorded in the user's usage as any lab
  call is. No key and no model address enters the job.
- **Cost, before approval.** On a user's own key, a plan that runs `submit_curation` shows on its
  card the server's estimate (`estimate_only=true`: genes, model calls, USD and minutes, no model
  call) and the cap the plan is approved with (`gateway/curation_estimate.py`). The estimate is
  one job, started when the first draft names the curation and awaited when the card is shown,
  until `AISCIENTIST_CURATION_ESTIMATE_WAIT_S` (default 90 s) after it started, so a plan edited
  while it runs adds no wait of its own; it is kept a week in the
  state directory for the same server, index, terms, model and prices, so the same curation is
  not estimated twice. An estimate not back by then does not hold the card: the step says its
  estimate is not finished, its cap is what is left of the budget (at most
  `AISCIENTIST_CORPUS_SCAN_MAX_COST_USD`, $20, a curation), and when the estimate comes back it is added
  to the waiting card and sets the cap; approval never waits for it.
  The cap is the estimate's upper end with half again as headroom, rounded up
  to $0.05, at least $0.50, never past what is left of the user's budget, unless the user set one: an
  amount written as a cap in the request or in a reply to the plan, or a value changed on the card
  (0 there gives it back to the estimate). A `max_cost_usd` the planner wrote into the step on its
  own does not count (`gateway/curation_cap.py`). The cap is written into the step's settings as
  `max_cost_usd`, which the run applies as an approved setting, and the step's text states the same
  amount, also where the planner wrote that no cap is set: the server does not start a curation whose
  estimate is above it, and the relay stops answering at it. A spike allowance for that amount (and
  20,000 calls) is announced for the key while the job runs, and kept one spike window (an hour) after
  it ends, while the job's calls still count there. Each relayed call is booked to the run and step
  that started the job. On the lab's shared model or the session's GPU there is no estimate job, and the card says
  the curation costs nothing on the API account.
- **Cache.** Model replies are kept in the user's tool cache
  (`$AISCIENTIST_TOOL_CACHE/retigene-rag/cache`), so a question asked again reads nothing
  twice. The server also keeps there a look-up of the index (about 32 MB, built by
  `submit_curation`), through which `verify_genes`, `record_verdicts` and `read_passage` read the
  sentences they need instead of loading the corpus in each call's job.
- **The agent's reading.** The registry's `outputs` place `verify_genes` (step "Read the A genes in
  their papers and record a verdict on each") right after `submit_curation` (`at: "next"`), before
  `get_genes`, with `record_verdicts` in the same step and 18 Scientist turns for it. The agent reads
  every page, records every A gene's verdict once, after the last page, and answers by
  `final_grade`. The server note names the two tools only when the pinned server has them.
- **Outputs.** The collector copies a curation's `genes.csv`, `sentences.csv`, `report.md` and
  `verdicts.json` to `artifacts/retigene/<curation_id>/` and names every server path by where
  the run keeps it.
- **Bounds.** `search_sentences` pages are at most 40 lines, `get_evidence` at most 20 rows
  `get_genes` at most 100 rows, `find_genes` at most 40 rows beside its complete list of
  gene symbols, and a `verify_genes` page under 11,000 characters; a page trimmed in transport
  points `next_offset` at the first gene it left out. `search_passages` is asked for 10 passages
  unless the call names fewer (the server's default is 5, its description says at most 10), and its
  result is bounded at 22,000 characters, so the ten reach the model. A longer result is trimmed to fit the transport bound,
  says how much was left out, and is kept whole in `artifacts/retigene/<tool>-<call>.json`,
  where `<call>` names the call's arguments, so a later call of the same tool keeps its own file.
- **Meetings.** The registry's `lookups` are `get_gene`, `find_genes`, `search_sentences`,
  `search_passages`, `read_passage`, `get_genes`, `get_evidence`, `find_mechanisms` and
  `get_mechanism_evidence`: a meeting's expert may
  check RetiGene's record of a gene, the mechanisms the papers state for it or what the papers say
  when it wants to. `submit_curation`, `build_mechanism_table`, `verify_genes` and `record_verdicts` (the server keeps which genes it has shown and which
  verdicts it took), `evaluate`, the status tools and the report tool stay with the plan.
- **Reference.** `evaluate` scores only against the bundled curator reference.
- **Gene-mechanism table.** `find_mechanisms` (at most 40 rows) and `get_mechanism_evidence` (at most 20 rows) read a
  table of the papers' HI, dominant-negative, gain- and loss-of-function statements, with no model
  call. A list of genes with a dominant-negative, gain- or loss-of-function mechanism in the RetiGene
  papers goes to them (`request_router.mechanism_of`); a haploinsufficiency list stays the curation's.
  `build_mechanism_table` builds the table through the session's relay as the curation reads: an
  estimate unless the call says otherwise, capped at $3 unless the call names a cap, never past the
  user's budget. The collector copies a completed build to `artifacts/retigene/relations/<build_id>/`;
  the lookups of later runs read the table in the index folder's `relations/`.

Every call the server answers records the server name, package version, release tag, image
digest, schema checksum and `runs_on` in the run manifest's `mcp_servers` list. Refused calls
and failed jobs are not recorded there. Responses, failed ones included, carry this identity
under `mcp`. The existing environment path
records the skill, image and command hash.

## Atlas binding

The configured package is `atlas-expression-exploration` 0.0.5, release
`atlas-expression-exploration-v0.0.5`, with this image:

```text
docker://ghcr.io/lijinbio/mcp-atlas-expression-exploration@sha256:e54a3fc5d25e48c5095bd777dbe89b5ad58916c6d0f4dafa0146a31eb3b9ba52
```

Its skill is `explore-atlas-expression-with-aiscientist-mcp`. The nine planner names
are `resolve_genes`, `submit_query`, `query_status`, `get_summary`,
`plot_dotplot`, `plot_violin`, `plot_featureplot`, `atlas_write_report` and `atlas_list_queries`.
`atlas_list_queries` is the server's `list_queries`: its description says only "Queries in this
server's data directory", so without the `atlas_` the model read it as a listing of the run's own
results. `atlas_write_report(query_id)` calls the server's unchanged `write_report` tool to
produce a query's `report.md`. It is the server's `report` tool: an Atlas plan that
wants a written report ends in an `atlas_write_report` step, and the run's
`report/report.pdf` is that Markdown, rendered. The gateway plan step `write_report`
(the model-written manuscript) is never dispatched to Atlas.
Its `outputs` are `get_summary`, `plot_dotplot`, `plot_violin` and `plot_featureplot`
after `submit_query`: a plan that runs a new query delivers the skill's table and all
three figures, and the report only when it is asked for.
Transport and registration are generic; `AtlasAdapter` in
`agents/atlas_expression.py` owns these domain restrictions and outputs:

- The primary dataset must be a `.h5ad` matching a normalized absolute path in the
  deployment's `AISCIENTIST_ATLAS_FILES` allowlist. Entries are semicolon-separated
  `label=/absolute/path.h5ad` pairs; a label ending in `latest` is not accepted.
  Without a valid configured atlas these tools are not offered; direct shell
  access stays blocked with an explicit deployment-not-configured message.
  A session copy is also accepted when the executor's `dataset_source` is listed.
  An explicit `atlas` argument must name the attached dataset or that authorized
  source; after validation it is omitted from the call so the server reads its
  bound session copy through `ATLAS_H5AD`.
- `ATLAS_OBS_COLS` (class, cell type, region, donor, by position) is chosen in the job from
  the attached file's observation column names and category counts, never its values. A role
  takes a column named or hinted for it (`majorclass`, `cell_type`, `tissue`, `donorid`, ...);
  the cell type and the donor, which the server requires, otherwise take the remaining column
  with the most categories, never a donor, sample, demographic or sequencing column for the
  cell type. Class and region are left empty when no column is named for them, and no role
  takes a column with a single value. The server then leaves out the tables and dot plot that
  need the missing column and says so (`skipped`, `note`): HECA's lens files have no class
  column, so their results are by cell type.
- `ATLAS_H5AD=$AISCIENTIST_DATASET` uses the attached dataset's read-only mount.
  Successful calls record the configured release label, resolved path, size and
  mtime in the manifest. Session copies also record `copied_from` in the manifest,
  without returning that source host path. Size and mtime are identity metadata,
  not a checksum.
- `submit_query` inherits the skill's 4 CPUs, 32 GB and `04:00:00`: the server streams the
  atlas's counts in chunks (2.2 GB peak on 3.18M nuclei) and does not load the matrix. The other
  eight tools have registry overrides of 2 CPUs, 16 GB and `00:30:00`. The outer
  executor schedules all calls; `submit_query` blocks under the inline executor.
- When the executor provides its user's tool cache, `ATLAS_HGNC` points to
  `$AISCIENTIST_TOOL_CACHE/atlas-expression/hgnc_complete_set.txt`. Without a usable
  cache the server keeps the table in this run's directory. The model cannot
  select a cache path or mount; the first download follows deployment network policy.
- `gene_resolution.tsv`, `summary_*.tsv`, PDF/PNG figures and `report.md` enter
  `artifacts/gene_expression/<query_id>/`. A finished query's `query.h5ad` is linked into
  the run's `result/gene_expression/<query_id>/`, with its `state.json`, `done.json` and
  tables in a hidden `.query/` there, which comes to the server when the run ends; a
  follow-up run of the chat that names the query links it from the earlier run on HPC3, or
  copies it back from the server once that run's folder is removed. Logs and job state
  remain in work storage. The executor mirrors deliverables to the website.
- The existing flat Atlas result fields are retained, with execution status and
  provenance protected from replacement by server data. Failed query states are
  reported as errors. Report Markdown is omitted from the transport response;
  summary rows are bounded and point to `full_table`, with `rows_omitted` recorded.
  Paths under the server's output root are rewritten to `gene_expression/...`.
  `gene_expression/mcp_result.json` holds the response without report Markdown,
  is replaced each call, and supplies evidence for other oversized results.

## Analysis bindings and outputs

`agents/mcp_analysis.py` is the trusted adapter for `cellqc`, `scrna-analysis`,
`scgpt-annotation`, `variant-annotation`, `phenotype-diagnosis`, `literature` and
`data-utilities`. These names cannot use the generic adapter. Their planner prefix
must begin with `mcp_`, such as `mcp_run_cellqc`.
Wire names remain unchanged. Atlas's behavior and default pin are unchanged.

Inputs come from the executor's bound dataset, dataset folder and attached input
records. An explicit `dataset`, `dataset_paths`, `path`, `vcf_path` or `regions_bed`
must identify an exact attachment (path or unique attached name); the bridge never
accepts a new host path from the model. The server's `<PREFIX>_DATASET` and
`<PREFIX>_READ_ROOTS` are derived from the mounted `AISCIENTIST_*` bindings. CellQC
uses the bound folder root so raw and filtered matrices remain available together.
scRNA's `input` is a run-local AnnData or ranking filename.
`SCRNA_CHECKPOINT_ROOT=$AISCIENTIST_WORK` allows its worker to import the preceding
CellQC checkpoint. A changed upstream QC handoff requires a new scRNA `analysis_id`;
the server records imported checkpoint identities and refuses stale reuse. The attached clinical case note overrides a model-provided
phenotype mapping text. The app's detected `mcp_variant_assembly` overrides variant
assembly arguments, and offline annotation retains the whole-VCF `max_variants=0`
contract. scGPT's `scgpt_annotate` runs on the GPU (`gpu_tools`) and also draws the
labels and the per-cell confidence on a UMAP; `mcp_scgpt_compare` then reads that
annotation from the same `analysis_id` in a CPU job and compares the labels with the
query's clusters or labels and marker genes. The row's `outputs` add the comparison to a
plan that annotates.

External references and models are deployment settings. `settings_env` admits only
explicit server-specific names listed in `mcp_analysis.py`, such as
`VARIANT_VEP_CACHE_DIR_GRCH38`, `SCGPT_MODEL_DIR`, `SCRNA_GENESETS_DIR`,
`LIRICAL_DATA_DIR`, `LITERATURE_CORPUS_ROOT` and `LITERATURE_MODEL_ENDPOINT`.
The bridge shell-quotes their current deployment values. Reference parents are
passed to the runner as trusted read-only mounts so sidecars work; mounting `/`
is refused. Environment names for credentials, executable commands, interpreters,
dataset bindings and read-root overrides are not accepted. Endpoint URLs cannot
embed credentials or query parameters. `settings_env` neither grants network
access nor supplies a secret. Operator credentials use the existing skill policy
and protected job-file staging; the collector redacts policy secret values from
JSON evidence as well as the returned response.

Model-backed tools resolve the selected session model once per call. A live
user-owned cluster allocation supplies its current endpoint. A saved API key or
shared gateway model uses `RelayBinding`: the job starts a token-protected
loopback chat facade and exchanges private request/response files with the
gateway. Provider credentials remain on the gateway, whose existing credential
proxy, key guard, data-boundary check, usage accounting and stop control apply to
every request. The requested model must match the bound session model; a global
deployment model never silently replaces it. The worker token is only a local
transport credential and is removed when the job exits.

The gateway also supplies a stable hashed model identity, so a fresh local relay
port does not invalidate an existing analysis. For a model with known pricing,
the trusted relay declares its usage protocol. Extraction receives the gateway's
token usage and per-call cost estimate, feeds the original pilot projection, and
stops if that projection exceeds `max_cost_usd`. The worker and gateway check the
running spend before each serialized call; the gateway also applies its configured
ceiling. A request already in flight can cross the threshold. Missing prices or
lost accounting stop subsequent priced calls, with unknown cost reported as null.
Unpriced endpoints continue to reject a positive cost cap.

The relay supports text messages, JSON-object requests, function tools and their
results, explicit tool choice, and buffered SSE responses. Unsupported API fields
are rejected. Native Anthropic uses provider-supported sampling and reasoning
settings, with adaptations surfaced by the gateway; JSON-object output is checked
after completion and an invalid object is a failed request with its real usage
still recorded. This is a bounded transport adapter, not a claim of compatibility
with every OpenAI API option.

The collector accepts `artifact_root` only inside
`$AISCI_DATA_DIR/<server>/<analysis_id>/`, refuses symlinks in sources and
destinations, and copies its regular files to
`$AISCIENTIST_ARTIFACTS/mcp/<server>/<analysis_id>/`. An explicit `checkpoint_path`
and CellQC's multi-species `checkpoints` may copy only regular `adata_*.h5ad` files
from that same analysis into `AISCIENTIST_WORK`. Failed results do not publish new
checkpoints. This is the bridge's only cross-server checkpoint handoff; arbitrary
returned paths are never followed.

Task-bearing calls retain full JSON evidence at
`mcp/<server>/<analysis_id>/tasks/<task_id>/<tool>.json`. Polling one task cannot
replace another task's evidence. A managed `<operation>.json` alias may advance
on a new scientific call; a status call refreshes only the alias already owned
by that same task. Untracked historical files are preserved. A server's
own `full_result` is read only when it identifies regular JSON within the same
analysis. Paths in the returned data and evidence are rewritten to artifact-relative
paths, checkpoint filenames or redacted attachment/server labels. Scientific prose
such as `(LCA3)/Retinitis` is preserved; a slash alone is not evidence of a server path.
Oversized responses retain a bounded view of scientific outcomes and a `full_result`
link. The adapter first removes duplicate flat fields and excess artifact navigation
before shortening evidence. A shortened view explicitly records omissions; missing
rows are not evidence of absence. Literature previews retain returned answers and
source identifiers, and phenotype previews preserve negative association findings.
Execution status and provenance remain protected. CellQC parameter declarations
identify supported fields separately from the values actually used by a completed task.
A server `status=error`, failed state or MCP error cannot become `status=ok` merely
because the containing process exited successfully.

Successful current outputs also populate the existing `tables/`, `figures/` and
`data/` report paths with real copies. A per-run ownership record tracks their
checksums: a rerun removes only its own unchanged stale copies, and polling an older
completed task cannot replace current report files or checkpoints. Namespaced
evidence remains available independently. Failed results do not replace those
successful compatibility outputs.

An explicit report-only follow-up can revise a finished run without rerunning
scientific tools. The normal plan review shows one `write_report` step targeting
the original run. Its durable review and prior report live under
`process/report_revisions/<revision_id>/`; the scientific plan and accepted run
state remain unchanged. The writer verifies each accepted full-result artifact's
task identity and checksum before constructing its report view. Historical
truncated claims are re-evaluated against those results. The session's selected
model, budget and cancellation controls also govern this revision.

CellQC's `result_directory` is separately confined and recursively inventoried.
Every regular file, including per-library matrices, is copied to the run's
`result/cellqc/`; links, traversal and special files are refused before publication.
The gateway's internal `data/cellqc_result.json` is rebuilt from that real inventory
and the verified run-local destination, enabling the existing ZIP, save and stage-out
flows. Only this internal pointer retains the destination's absolute path; public
MCP evidence uses relative paths. Nested result paths retain their directory structure
in downloads and saved datasets. Atomic export staging and rollback directories stay
on the result filesystem so separate Apptainer bind mounts do not cause cross-device
renames. Incomplete internal directories prevent stage-out rather than appearing as
valid scientific results.

## Dedicated literature routes and local retrieval

The console's corpus curation and PubMed answer routes require the reviewed native
literature server and use its image through `gateway/literature_mcp.py`. They
retain their plan/spec review, public-corpus cache, cancellation, curation tables,
and download layout. The selected session model is used for extraction, including
native Anthropic, the lab's shared model, or the session's existing cluster model.
No second GPU/model is provisioned implicitly. Paid scans pass the remaining cost
cap without rounding a small positive amount to zero. Failed pilots are recovered
through the same analysis's status tool so their measured spend and stop reason
remain available; a failed scan does not publish or cache completed tables.
PubMed and corpus retrieval use separate analysis identifiers because they run
concurrently. The complete synced JSON is read only from the expected tool and
analysis under this run's artifacts. An unregistered or unavailable server produces an
explicit availability error; no retired scientific implementation is imported as fallback.

The local corpus mirror can use the published server without an HPC connection:

```bash
AISCIENTIST_LOCAL_CORPUS_MCP=docker
AISCIENTIST_LOCAL_CORPUS_ROOT=/srv/corpus/retigene
```

This is opt-in. The service user must already have Docker access, and an operator
must pre-pull the exact literature image digest in `AISCIENTIST_MCP_CONFIG`.
The installed skill must bind that same image. The root contains the versioned
`current/mechanism_cache/`, manifest and `hf_cache/` used by the existing mirror;
flat mirrors also work. A cache-only mirror need not contain the source PDFs.
The local runner invokes only `search_corpus`, verifies the actual stdio schema
against the reviewed snapshot, and uses the image's native MCP client/server.
It imports no scientific server code into the gateway.

The container has no network, credentials, home or Docker socket mount. Its root
filesystem and corpus/model mounts are read-only; only a private run directory
and bounded `/tmp` are writable. It runs as the service user's numeric UID with
2 CPUs, 8 GiB memory, 128 PIDs and a 10-minute timeout. Cancellation removes its
uniquely named container. The existing mirror-freshness check still decides when
HPC retrieval is preferred. Without a connected cluster or explicitly configured local
runner, retrieval reports that capability unavailable. Plain conversation remains available.

Public lookup is separately enabled with
`AISCIENTIST_LOCAL_PUBLIC_LITERATURE_MCP=docker`. It runs only the fixed native
`literature_search` command, with outbound network access but no corpus/model-cache
mount or model credential. This does not enable network access in the offline corpus
container. Both local modes require the operator to pre-pull the reviewed image;
the app does not change Docker permissions or mount the Docker socket.

The published literature 0.0.3 digest was exercised on the Eye Server using its
existing public mirror and offline PubMedBERT: live schema verification and a
PRPF31 retrieval returned two passages in 19.12 seconds with network disabled.
An in-flight cancellation left no owned container. The final literature 0.0.4 image
also completed real public Europe PMC lookup on the Eye Server, returning three
identifiers without an HPC or model call. These are scoped retrieval checks, not
generative-model or full-corpus extraction acceptance.

## Exporting and reviewing a catalog

The released common 0.0.2 CLI's `tools` command omits input schemas.
`scripts/export_mcp_tools.py` uses MCP `Client.list_tools` over stdio to export
the full descriptions and input schemas. It follows pagination, rejects duplicate
names and repeated cursors, and applies a total timeout. It initializes and lists
the server only; it does not call analysis tools.

For a release update, export from the released digest-pinned image when available:

```bash
image='docker://ghcr.io/lijinbio/mcp-atlas-expression-exploration@sha256:e54a3fc5d25e48c5095bd777dbe89b5ad58916c6d0f4dafa0146a31eb3b9ba52'
apptainer exec "$image" python - --server atlas-expression-exploration-mcp \
  < scripts/export_mcp_tools.py > /tmp/atlas-tools.json
sha256sum /tmp/atlas-tools.json
```

Review the exported descriptions and schemas, the release's image digest, the
skill binding and any adapter requirements before updating the registry and its
checksum. Schema changes are reviewed code changes, not runtime discoveries.
The released CLI does not attest the live schemas on each call: keeping the
snapshot paired with the exact release image is part of this review contract.

The Atlas snapshot is that export from the 0.0.5 image named above (`mcp` 2.3.0). It has nine
tools; `get_summary`, `plot_dotplot` and `plot_violin` say what they give for an atlas without a
class column.

The retigene-rag 0.0.12 snapshot is the same export from its released image. It has seventeen tools:
the twelve of 0.0.6, `verify_genes` and `record_verdicts`, and the gene-mechanism table's
`find_mechanisms`, `get_mechanism_evidence` and `build_mechanism_table`. `search_passages` ranks by
meaning and words, at most 3 passages from one paper, and its `terms` weigh instead of filtering. The
cellqc listing is that of 0.0.5, exported from the 0.0.6 image; 0.0.7 changes no tool definition (it
hands each library's diagnostic plots on under `figures/`).

### Explicit ordered workflows

A request such as `Run exactly these registered MCP tool calls in this order`,
followed by numbered `` `mcp_tool_name` {"argument": "value"} `` entries, is treated
as a structured plan input. Every name must belong to a configured analysis
adapter, every JSON object must be complete and unambiguous, and the live tool's
full input schema validates it before review. Unavailable tools fail planning.
This applies to the registered literature pipeline and other analysis servers;
ordinary literature questions still use the search/curation console.

The plan document stores all supplied settings directly, including nested arrays,
objects and multiline source code. The normal plan card still permits approval,
edits and cancellation. It does not add analyses or a report step to this literal
call list. During execution the approved settings are the complete argument
object: omitted fields retain server defaults, the model cannot add `rerun` or
change an omitted scientific setting, and another scientific tool is refused for
that step. Read-only metadata/status checks remain available. The session's
selected model, resource, billing, budget and cancellation paths are unchanged.
## Saved plans across tool retirement

Restoring a saved plan does not rename retired scientific tools automatically. A
pending step that names an unavailable migrated tool requires a replacement plan
and normal review. The error names a replacement only when the reviewed analysis
server registers that exact wire identity and its public name is in the live
catalog. Completed historical steps can still be reused without reinstalling the
old implementation. Their original settings and evidence remain unchanged.

Continuations restore the complete approved YAML document and planning context,
including nested JSON arguments and explicit workflow scope. Changing a typed
step through the existing re-run flow opens the normal editable plan card in the
same run before execution. The waiting card also saves the continuation's prior
rounds, so a gateway restart does not turn that review into a new analysis. On
approval, the reviewed tool and settings replace the old step's pins, while the
change reason still informs downstream dependency selection. A reviewed plan
containing only registered job-status calls uses the exact-call guard and cannot
launch a new scientific job. Prose-only historical continuations retain their
existing behavior. Added, removed or reordered steps require a newly reviewed
study rather than silently changing continuation indices.


### Recovering completed task evidence

An explicit original run ID plus `sN: registered_status_tool {JSON}` lines opens
normal review of that run. Every requested task must match a completed accepted
receipt from that original step, including server, analysis ID and task ID. All
retained steps must have accepted evidence. Ownership, conversation and the exact
recorded RunHome are checked before review; a missing original workspace stops
recovery. This narrow path does not require an AnnData checkpoint for literature
or phenotype tasks. Ordinary analysis continuation keeps its checkpoint checks.

Approval preserves the question, step identifiers and unselected steps, and executes
only the selected status calls. Requests cannot add tools or change a verified task.
Prior process records, plans and reports are archived with SHA-256 before the review.
Full corrected responses get separate owned task paths; untracked historical aliases
are kept as evidence rather than silently replaced.

### Revising reports from accepted results

A report-only request names an existing run in its original conversation and opens
a one-step report review. The revision reads checksum-verified accepted full-result
artifacts and preserves the scientific plan and run state. Both the manuscript and
technical report receive that same evidence and the correction instructions. Old
planning disclosures, critiques and claim-audit statements remain labelled as
historical, not re-validated conclusions. Brief/QC templates cannot skip the approved
correction. A revision may use the selected session model and report rendering jobs;
it does not resubmit scientific tools. Earlier reports and each revision's grounding
manifest remain in the run's evidence.
