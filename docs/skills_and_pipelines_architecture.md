# Tools, skills and pipelines

A run has three kinds of capability to draw on. They differ in who may change them and in how
much of the model's context they cost.

| Layer | What it is | Can the model rewrite it? | Where |
|---|---|---|---|
| **Tool** | Fixed, tested code the Scientist calls by name. Most tools are Slurm jobs on HPC3. | No | [native MCP packages](https://github.com/lijinbio/aiscientist-mcp) and [platform utilities](../src/aiscientist/tools/README.md) |
| **Skill** | Guidance for registered native tools, optionally with a code template the Scientist adapts. | Code templates can be adapted; native server implementations cannot. | the configured pinned [`aiscientist-skills`](https://github.com/lijinbio/aiscientist-skills) release, and the induced-skill directory |
| **Pipeline** | A protocol for a whole study. It steers the PI's plan and names the tools it composes. | No | [`preset_pipelines/<name>/`](../preset_pipelines/README.md) |

A new scientific tool needs a native server release, exported schema and reviewed application catalog
binding. Skills and pipelines add folders to their respective registries; a curated skill also needs
a new pinned release. Instruction-only MCP skills describe existing registered calls and do not
require a reference script or permission to rewrite the server's scientific implementation.

Which layer a new capability belongs in: code that carries infrastructure (a Slurm job, a
checkpoint, a container, an external service) or that must behave the same in every run is a tool.
Analysis code that has to be adapted to each dataset is a skill. The order and the rules of a kind
of study are a pipeline.

## Tools

Scientific tools live in independently released MCP packages. The application's reviewed
[catalog](../src/aiscientist/agents/mcp_catalog/mcp_servers.json) pins the server version,
image digest, full input schemas and executor settings. `agents/mcp_bridge.py` registers
those descriptions and `agents/mcp_analysis.py` runs the contained CPU or GPU server,
collects complete task evidence and returns a bounded response. The installed skill must
bind the same image. Server settings and reference mounts are operator configuration.

The remaining platform tools use `TOOL.md` manifests and `tools/catalog.py`; their
[index](../src/aiscientist/tools/README.md) is generated from those manifests. The app
retains staging, metadata, report and CodeAct infrastructure, not copies of the migrated
scientific algorithms.
The platform adds its own tools to that list: `finish`, the HPC3 shell tools when the session has a
shell, `describe_environment`, and the tools that read the other layers (`read_skill_reference`,
`search_skills`, `read_tool_source`). The code tools, `run_code` (the sandbox a skill's code runs
in), `run_shell` and `run_in_environment`, are offered only where the deployment allows
model-written code (see [Model-written code](#model-written-code)).

Every tool's name, description and argument schema is in the model's tool list on every step. That
cost grows with the number of tools, which is why adaptable analysis code is kept in skills.

## Skills

A skill is any folder that holds a `SKILL.md`, at any depth, in the Agent-Skills layout. Only
`SKILL.md` is required: its front matter gives `name` and `description`, and its body is the
guidance. A longer skill bundles files beside it, usually a `scripts/reference.py` template. The
format and the rules for writing one are the registry's:
[CONTRIBUTING.md](https://github.com/lijinbio/aiscientist-skills/blob/main/CONTRIBUTING.md)
and its `template/`. A skill is added by a pull request there and reaches AiScientist with the
next release the platform pins.

`agents/skills.py` loads skills from two places:

- the curated library: the pinned release of the
  [`aiscientist-skills`](https://github.com/lijinbio/aiscientist-skills) registry (see
  [The pinned registry release](#the-pinned-registry-release)). Without an installed release there
  are no curated skills, and the log says so with the command that installs it;
- the induced-skill directory (`AISCIENTIST_INDUCED_SKILLS_DIR`), outside the repository, where
  the platform writes the skills it learns from runs.

The loader reads both again before a step whenever their files changed, so a newly installed
release, or an induced skill added, edited or removed, takes effect at the next step of a running
analysis, without a restart. A curated skill always wins over an induced skill of the same name.

### Declared outputs

A skill may list the files it should leave under `$AISCIENTIST_ARTIFACTS`, in its front matter, at
the top level or under `metadata:` (there also as a JSON string, for a registry that keeps every
metadata value a string):

```yaml
outputs:
  - path: tables/de_*_vs_*.csv        # a path or glob under $AISCIENTIST_ARTIFACTS
    kind: table                       # table, figure, h5ad, json, report_section or folder
    description: One row per gene with log2 fold change, p-value and adjusted p-value.
    required: true                    # the step is incomplete without it (true when left out)
```

`agents/skill_outputs.py` reads and checks the declaration; an entry it cannot use (an absolute
path, `..`, an unknown kind, no description) is left out and the log says why. What the platform
does with it:

- **The agent** gets the outputs with the skill: `read_skill_reference` returns them, and the brief
  of a step the plan assigned the skill to lists them.
- **The plan** shows each step's expected outputs on its card, so the researcher sees what a step
  will give before approving the plan.
- **After the step** each declared output is looked for: a file matching the path, written or
  copied back during this step, not empty (a table needs a data row), and for a figure not one flat
  colour. A required output that is not there goes to the Critic, which may not accept the step;
  after the revision budget the step ends unaccepted, and the technical report's Diagnostics name
  the missing files.
- **The results**: `process/declared_outputs.json` records each step's check. The Results panel
  labels each matched file with its declared description and step, and the result's
  `croissant.json` uses the description for that file.

A skill without `outputs` works as before: nothing is checked and nothing is shown.

### Declared exploration

After a step is accepted, the PI may read its result and propose a hypothesis with a step that
tests it (`_explore_after_step` in `agents/research_lab/`). The proposed step runs only if the
user approves it. This happens only after a step that uses a skill declaring it:

```yaml
metadata:
  exploration: "true"
```

A step uses a skill when the plan assigns it (`skill:`), when the step's text names it, or when the
step's tool names it in its `TOOL.md` (`run_cellqc` names the CellQC skill). A step with no skill,
or whose skills do not declare `exploration`, is not explored. The deployment's
`AISCIENTIST_HYPOTHESIS_DRIVEN` can still turn exploration off everywhere.

### Declared report

A run writes a report only when its plan has a `write_report` step. The step is planned, last, when
the request asks for a written report (a report, write-up, manuscript, PDF or DOCX), or when a skill a
step uses declares one:

```yaml
metadata:
  writes-report: "true"
```

The step shows on the plan card like any other: removing it there, or a note such as "drop the report
step", leaves it out. The Scientist does not run it. Once the analysis steps are done, the gateway
writes the report from the accepted results (`_write_report` in `gateway/app.py`): the manuscript, its
references, verification statement, PDF and DOCX, and the technical report. A run without the step
ends with its answer in the chat and `report/summary.md`. A run that only did quality control gets
the QC reply. The report of a finished run can be written later with the MCP tool `write_report`
(`docs/development/metadata.md`).

A skill whose MCP server writes the report of its own results gets that report instead, in the
server's fixed format, with no model-written text. The server row in `mcp_servers.json` names the tool
(`report`): Atlas expression's `atlas_write_report` and RetiGene's `retigene_write_report`. When a
report is wanted, the plan ends in one step for each such server the plan uses, which the Scientist
runs like any other step (`fixed_report_step` in `research_lab/step_kinds.py`). The gateway then makes
`report/report.md`, PDF and DOCX from the Markdown those calls wrote, by code
(`reporting/fixed_report.py`; the sources are listed in `process/fixed_report.json`): no self-review,
references, verification statement or technical report. The MCP tool `write_report` remakes such a
run's report from those sources, again with no model. The `write_report` manuscript is planned only
when some analysis step uses a skill without such a tool; a plan that mixes both kinds gets both. With
no report wanted, the plan has neither.

### How a skill reaches the model

A skill's text enters the model's context only when a step uses it:

1. **The list.** Each step's brief lists every skill as `- <name> — <description>`, grouped by
   category. There is no cap on the list.
2. **The guidance.** `read_skill_reference(name)` returns the body of `SKILL.md` and the names of
   the bundled files.
3. **The code.** `read_skill_reference(name, file="reference.py")` returns one bundled file.

Where model-written code is allowed, the Scientist adapts the template and runs it with `run_code`,
or runs its shell commands with `run_shell`; otherwise a skill with no tool of its own is guidance
only. `search_skills(query)` ranks the library by keyword overlap with the name, the description
and the body.

### What a skill's code gets at run time

A `reference.py` is a template to rewrite, not code to run as it is. In `run_code` it reads the
run's checkpoints from `$AISCIENTIST_WORK` and writes deliverables under `$AISCIENTIST_ARTIFACTS`
(`tables/`, `figures/`). Files the user attached beside the primary dataset (a reference atlas, a
BED panel) arrive read-only as `$AISCIENTIST_INPUTS`, a JSON list of `{name, role, path}`; the one
marked as reference is also `$AISCIENTIST_REFERENCE`.

A skill whose steps are command-line programs that no tool runs (an R or Snakemake pipeline)
declares the environment they need in its `SKILL.md` `metadata`, with the value a `TOOL.md` uses:
`image` is `bioconda:<pkg>=<version> ...` (built from conda-forge and bioconda) or a pinned
`docker://` image, and `cpus`, `mem_gb` and `time_limit` are optional. The skill list marks such a
skill, and the Scientist runs its commands with `run_in_environment(skill, command)`: a CPU Slurm
job on HPC3 inside that image, with the bound dataset read-only at `$AISCIENTIST_DATASET_ROOT`, the
skill's bundled files in `$AISCIENTIST_SKILL_DIR`, and a working directory that persists across
calls (`$AISCIENTIST_ENV_DIR`). The image is built once, at first use, for the whole lab:

- every recipe is its own image, so two skills never share installed packages, and a changed
  recipe is a new image;
- an image is never re-solved: its lock file (the exact packages and URLs) sits beside it as
  `<image>.sif.lock.txt`;
- builds read the lab's shared conda download cache, so a package is downloaded once.

An unpinned solve takes the newest version of everything, so a recipe pins what matters. A
declaration that fails validation (a floating `:latest`, an unpinned first package) is ignored with
the reason logged, and the skill still loads as guidance.

### How a plan uses a skill

- **The PI sees the library when it plans.** Every draft carries the skill list after the tool
  list, with each description kept up to 1,024 characters. A step that needs a skill is planned as
  a `run_code` step that names the skill in backticks (with model-written code off, as a step that
  names the skill and no tool, which is then not available). The prompt tells the PI to prefer a tool
  whenever one covers the step, and to describe a skill's method only as its description states it.
  So a skill's description must name its method.
- **The plan says which skill each code step uses.** Once a plan is drafted, each new step that
  writes code (no tool, or `run_code` / `run_shell` / `run_in_environment`; not a literature step)
  is matched to a skill. A step whose text names a skill (an old name too) gets it as written; the
  rest go to one model call that reads the skills' descriptions, with the skills the research path
  names as hints. A name that is not in the library is dropped, and a failed call leaves the plan
  as it is. The model's match goes to one step per skill, the first in plan order: a later step
  that compares, tabulates or plots what that step produced gets no skill, unless its own text
  names one. The match is the step's `skill:` in the internal plan document, shown on the readable
  plan card, where the researcher can take it off and review the updated step before approval.
  Settings are edited through the card's structured values; validation errors explain what needs
  correcting. The normal review, approved-plan and history views do not expose the raw document,
  which is retained internally for validation and execution.
- **A step runs with its skill in hand.** The brief of a step the approved plan gave a skill holds
  the skill's SKILL.md and its first script (cut at 12,000 and 16,000 characters, with where to
  read the rest), and tells the Scientist to adapt it rather than write the analysis anew. The step
  runs in that skill's scope: the run's `manifest.json` records it, and every `run_code` of the step
  carries it (a registry skill's declared access) without the model naming it. The scope ends with
  the step, so a skill never reaches another step, including steps running in parallel. The Critic
  gets the skill, its own functions and the code of each `run_code` and `run_in_environment` call
  of the step, and asks for a revision when the step replaced the skill's method without saying
  why. A step with no assigned skill is pointed at the skills its text names.
- **The Critic reads the code the step ran.** `agents/skill_code.py` finds a skill's own functions
  in its scripts and the Python blocks of its SKILL.md: its calls into the libraries it imports
  (`sc.tl.score_genes` is `scanpy.tl.score_genes`), apart from the standard library, reading and
  writing files, and numpy, pandas, matplotlib, seaborn and anndata (which count only for a skill
  that calls nothing else); the functions it defines; and the programs it runs through
  `subprocess` (`bcftools`), apart from shells and interpreters. Each script of the step reaches
  the Critic in full while the step's scripts fit in 24,000 characters. Past that, short scripts
  stay whole and long ones share the rest equally: each keeps the lines that call the skill's
  functions, then the lines around them and its first and last lines, and marks what it leaves
  out. At most 12 scripts are shown, those that call the skill first. For each script the Critic
  is told which of the skill's functions it calls.
- **No plan, no run.** The PI's planning replies are kept in the run's
  `process/plan_replies/`. A reply that is not a plan is sent back once with a request for the plan
  in its format; if that fails too, the run stops with that message and runs nothing. A revision
  that cannot be read keeps the plan the researcher had.

### The pinned registry release

`configs/skills_registry.json` pins `lijinbio/aiscientist-skills` release `v0.2.13`,
the published migration release paired with the seven analysis MCP image pins.
A branch name such as `main`
is refused. The config also lists the tiers to load (`core`, `verified` and `community`)
and the releases root. Community remains enabled using the existing tier mechanism:
`explore-atlas-expression-with-aiscientist-mcp` is community in v0.2.13 and is not promoted
locally. Each key has an `AISCIENTIST_SKILLS_REGISTRY_<KEY>` override.
Updating skills means changing the tag and installing the release.

An optional `repository` pins the GitHub source (default
`lijinbio/aiscientist-skills`). Its environment override is `AISCIENTIST_SKILLS_REPO`,
shared with the deploy script. A reviewed fork's tag therefore resolves to that
fork, and the runtime's release information includes the repository. Repository
names are validated as owner/repository slugs; URLs and shell syntax are refused.
When deployment provenance exists beside the installed release, the loader checks
its repository and tag before loading assets. The deploy script requires matching
provenance before reusing a cached version, preventing a same-version fork switch
from silently reusing the old source. Manual checksum-verified development
installs without a deployment record remain supported.

`agents/skills_registry.py` reads `skills/releases/<version>/`, which holds the release's three
assets as published: `aiscientist-skills-<version>.zip` (every skill folder at its catalog `path`),
`catalog.json` and `SHA256SUMS`. Releases with one `<name>-<version>.zip` per skill are still read.
The folder is outside git (`.gitignore`), and an app release never ships or deletes it. On the
server `deploy/deploy_skills.sh` installs it; a development checkout that needs skills downloads it:

```bash
gh release download v0.2.13 -R lijinbio/aiscientist-skills -D skills/releases/0.2.13
(cd skills/releases/0.2.13 && sha256sum -c SHA256SUMS)   # leave the zip packed
```

The loader checks `SHA256SUMS` against `catalog.json`, the bundle or every skill zip, and every
unpacked file, and refuses the release if any is missing or differs. A refused release gives no
curated skills at all, logged as an error, and the rest of the platform keeps working; so does an
absent one, logged as a warning that names the command above. The skill list comes from the
catalog: name, description, tags, version,
tier and requirements. `requirements.compute` is also exposed as `metadata["compute"]` for plan
estimates.

Registry names use hyphens (`compare-two-groups`). A skill also answers to the underscore form of
its name and to any names in `metadata.aliases`, so plans, preset pipelines and older runs that
name a skill by an earlier name (`pairwise_de`) still find it; an exact name always wins.
In the registry layout the code sits in `scripts/`: `read_skill_reference` offers
`reference.py`, else `scripts/reference.py`, else the first file in `scripts/`.

A registry skill gets only what it declares. When it is read with `read_skill_reference`, or named
in `run_code(skill=...)` or `run_in_environment`, the code runs in a container with GPU, secrets and
tools limited to its declaration. Network follows `requires-network`: `install` and `runtime` run
with the network every other snippet has (a skill's own steps install its software, as the
registry template's `mamba create` does), `none` runs offline and may only use an image that is
already built. `AISCIENTIST_SANDBOX_NETWORK=0` turns the network off for all of them. Its `scheduler` says whether the skill needs
Slurm: the platform runs every snippet as a contained Slurm job whatever it says, and code inside
that container cannot submit jobs of its own, so no skill gets scheduler access. The local sandbox
refuses a skill that requires a scheduler or a GPU. Uncontained local execution, the
Slurm-to-host fallback, the dependency preflight and `run_shell` are refused for it. Each secret it
names is read per call from the server's `AISCIENTIST_SKILL_SECRET_<NAME>`, passed to the job in a
private temporary file, and redacted from the output the model sees.

Every run's `manifest.json` lists the skills it used, with name, version and release tag.
Successes and errors are counted per release, skill and version in one file for the deployment,
`<AISCIENTIST_STATE_DIR>/skill_versions.sqlite3` (`AISCIENTIST_SKILLS_REGISTRY_STATS` overrides
it), so a broken version can be found and the pin rolled back. A registry skill is counted once
per plan step whose code ran its method: a `run_code` call that calls one of the skill's own
functions (every call, for a skill whose code has none to find), a `run_in_environment`
command, or a registered tool call bound to the skill (for example `mcp_run_cellqc` through its
reviewed MCP catalog binding; platform tools can also declare `skill:` in their manifests).
The step is a success when one of those calls succeeded and an error when none did. A
step that only listed files or read what another step made is not counted. The attempts of one
step are one use: a revision that succeeds turns the step's error into a success. Outside a plan
step each call is counted as it ends. A call the user stops is not counted.

### Skills learned from runs

With `AISCIENTIST_SKILL_INDUCTION=1`, `AISCIENTIST_INDUCED_SKILLS_DIR` set and model-written code
allowed, a run ends with an induction step (`agents/skill_induction.py`):

1. The candidates are the successful `run_code` calls of the steps the Critic accepted.
2. A model decides for each whether it is a reusable procedure, and if so generalizes it: the
   dataset's paths, columns and thresholds move into a config block at the top. The prompt's
   default answer is no.
3. Checks that do not depend on the model follow: a plain snake_case name, code that compiles and
   is between 120 and 12,000 characters, no clash with an existing name. At most two skills are
   kept per run.
4. The skill is written to the induced-skill directory as `<name>/SKILL.md` and `reference.py`,
   never into the repository and never over an existing folder. An improved version of an existing
   skill is written beside it as `<name>_v2`, and lists show only the newest version; the older
   one can still be read by name.

**An induced skill is reviewed before any model sees it.** It is one run's code turned into a
template, and it can carry that dataset's file format and column names. Everything in the
induced-skill directory starts as `pending`. An admin approves or retires it in the console's
*Admin → Skill review* tab, which shows its `SKILL.md`, its code and the step it came from. Only
approved skills are listed for planning, for the Scientist and in search. The decisions are kept
in `_review.json` in that directory and take effect at the next step of every run. A pending skill
still reserves its name, so the same procedure is not learned twice. An induced skill records
the run it came from (`origin_run`), which is also the id of that run's skill request.

## Model-written code

`AISCIENTIST_MODEL_WRITTEN_CODE` is a deployment switch, off by default. Off, every task rests on a
tested tool or skill, or it is not offered, for every account, admins included
(`agents/code_policy.py`):

- **Tools.** `run_code`, `run_shell`, `run_in_environment`, and `request_environment` and
  `install_package`, which only serve them, are not offered to the model, and a call to one is
  refused at dispatch. Reading goes through the lookups (`inspect_dataset`, `list_dir`, `read_text`,
  `find_files`, `stat_path`, `disk_usage`, `search_skills`, `read_skill_reference`). `read_text`
  reads a file a page at a time: whole lines that fit what the model is shown, with `next_offset`
  to read on, so a result table an MCP tool wrote (the Atlas `summary_*.tsv`) is read in full. A
  refused call counts as a failed one: once the step has a result, two of them end it on that
  result. The image runner that runs every MCP server's call is the platform's, not a model tool,
  and is not affected.
- **Plans.** A step needs model-written code when its tool is a code tool or it names no tool (a
  literature step and the report step run their own; a step that names an HPC3 lookup such as
  `read_text` is that lookup's step). Such a step is not accepted, whatever the
  plan came from (`agents/research_lab/code_gate.py`): the first draft, the plan review, a revision
  in chat or a hand edit, a saved plan shown again, the autonomous path and a campaign's next cycle
  take it out, together with any step that needs its output; exploration and the alternatives
  after a failed step do not propose one; an approved saved plan or a resumed run that would run
  one is refused and planned again. The rest of the plan runs. When the plan held a step and
  nothing but the report step is left, nothing runs and no job is submitted; a plan that holds no
  step (the report step alone, say) runs as it would with the switch on. The card, the reply and
  the skill request list the steps the current plan holds: a whole redraft in chat replaces them.
- **What the user is told.** The plan card, before approval, and the reply list each such step:

  > **Not available:** no tested tool or skill does "<step>". The closest skill is `<skill>`: <what
  > it does>. It does not <what is missing>.

  > **Not available:** no tested tool or skill does "<step>", so we cannot do this yet. The request
  > has been recorded for the team.

  The closest skill and what it lacks come from one `classify` call, or from a skill the step's own
  text names. A template skill (its values marked `ADAPT`) is named this way and does not run:
  filling it in is model-written code. A step that needs a held step's output says which.
- **Skill requests.** The run is recorded as a skill request as soon as its plan holds such a step,
  with each step and the closest skill named for it.
- Skill induction is off.

Turned on (`=1`), model-written code runs as described in the rest of this page, and its results
are labelled untested.

## Untested code and skill requests

This section applies where model-written code is allowed. Only a tool is tested code. A step whose result came from `run_code`, `run_shell` or
`run_in_environment` ran code the AI wrote during the run, even when it adapted the code of a
vetted skill that the plan assigned to the step, or followed a pipeline. `agents/code_provenance.py`
labels every step from the calls it made, by the rule the QC-only chat reply uses to tell a check
from an analysis (`agents/scope.py`):

- **untested**: its code wrote a table, figure or file, or code ran and no tool did;
- **tested**: a tool produced the result, even if code then only read that result to check it;
- **none**: the step only looked things up, or nothing succeeded.

The user sees the label twice. The plan marks a step whose tool is a code tool as *Untested code*
before it is approved, beside the step's vetted skill when it has one; approving the plan is the
consent, and no step asks again. After the run, the chat reply, the report and the technical
report open with a notice that names the accepted steps whose results came from untested code, and
`process/untested_code.md` holds the code of every attempt, failed ones included, cleaned of this
server's paths and of key-shaped tokens like the run's event log.

A run with an untested step, or with a step where only code was tried and nothing worked, is a
**skill request** (`gateway/skill_requests.py`). The request is recorded instead of refused. The
record holds the request and the earlier turns of the chat, the datasets' metadata (never the
data), the pipelines that steered the plan and the vetted skills its code ran under, every code
attempt with its outcome, the files it wrote and the Critic's verdict, the number of audited claims,
the skill induced from the run if any, and a structured summary: goal, inputs, outputs, methods,
category, the closest existing pipeline, skill or tool, and what is missing. The summary is the
run's last model call, made once the reply, the reports and the files are out: one `classify` call
through the run's own model, counted in the run's usage as "Skill request summary". A reached
budget never asks the user about it; the summary is then built from the record by code. Records
are JSON files in `<AISCIENTIST_STATE_DIR>/skill_requests/`, mode 0600, scrubbed of credentials,
key-store paths, server paths, e-mail addresses and SSN- or MRN-shaped numbers. Past
`AISCIENTIST_SKILL_REQUEST_RETENTION_DAYS` (365) the request text and the code are dropped and the
summary stays. `AISCIENTIST_SKILL_REQUESTS=0` stops recording, and nothing is recorded without
`AISCIENTIST_STATE_DIR`; the labels stay either way.

Admins read the records in the console's *Admin → Skill requests* tab: filtered by status
(new, planned, in progress, released, won't do), grouped by category and closest skill with the
number of requests and of accounts, each with its code, a status note and a history.

## Pipelines

A pipeline is a folder with a `SKILL.md` whose front matter gives `name`, `description`, the
`tools` it composes, the `data_type` it is for (`scrna` or `variants`) and the `outputs` its tool
steps leave, and whose body is the guidance the PI plans from. A pipeline's output entry is a
skill's (see [Declared outputs](#declared-outputs)) plus the `tool` whose step writes it: a plan
step that runs that tool shows the entry and is checked for it. A `PROTOCOL.md` beside it is the same protocol written for a
researcher to read and audit; the platform does not load it. `agents/preset_pipelines.py` loads
the folders when the gateway starts.

A pipeline steers the plan and does not replace it. The PI still drafts the steps for the actual
dataset and question, the user reviews and edits the plan, and the Scientist and the Critic run
and check every step.

How a run gets its pipeline:

- **By the dataset.** At the start of a run the platform reads what the dataset is. If one
  pipeline matches that data type it is chosen directly; if several match, a model picks among
  them from the question and the dataset profile; if the data type is unknown, the model picks
  from the whole library or answers that none fits, and the PI then plans from the tool and skill
  lists alone.
- **No automatic choice** when the request limits the run to named analyses ("only QC"): a
  protocol lays out a whole study, which the user has just declined.

When a pipeline is loaded, the console shows the tools it composes and marks those this deployment
cannot run.


## Atlas expression MCP bridge

The v0.2.13 bundle SHA-256 is
`076eb5890ee6157400dc146ec42396c1cc6045b6f6c1899435f1cecbb395f3a3`.
Install the three release assets and verify `SHA256SUMS` as above. The loader
continues to verify the entire release before exposing skills; no analysis code
or unverified copy of the skill is bundled into AiScientist.

`agents/mcp_bridge.py` exposes the server's nine typed capabilities from the reviewed
schema snapshot pinned by `src/aiscientist/agents/mcp_catalog/mcp_servers.json`. Registration reads local
files and verifies the snapshot checksum; it does not contact the server. The
allowed skill, an image executor and at least one valid atlas in
`AISCIENTIST_ATLAS_FILES` must be available; without an atlas the planner is not
offered these tools. The skill's image must exactly match the registry's digest pin.
The bridge calls
`aiscientist-mcp --server atlas-expression-exploration-mcp --timeout 15000 call <tool> '<json>'`
through `run_in_environment`. The image's bundled client starts the MCP server
over stdio; the gateway needs no MCP or scanpy installation. The server owns
resolution and analysis; `AtlasAdapter` in `agents/atlas_expression.py` owns the
attached-atlas checks and deliverable collection. The
[MCP bridge contract](development/mcp_bridge.md) describes configuration, schema
export, execution policy and the supported CPU-only boundary. The other 23
application tools retain their existing implementations.

Follow `resolve_genes` -> `submit_query` -> `query_status`
-> `get_summary`, the three plot tools -> `atlas_write_report`; `atlas_list_queries` lists
only this run's queries. Pass all requested names together, unchanged. Report
CRALBP -> RLBP1 (alias), ABCR -> ABCA4 (previous symbol), rho -> RHO (case), and
any unresolved or ambiguous names from the server. Report donor support with
expression claims; these are descriptive summaries, not differential tests.

Attach the HECA `.h5ad` as the primary dataset, either at its shared, immutable
path on HPC3, visible to the compute nodes, or as a read-only file bound as
server data on the gateway host. A server file reaches HPC3 as the session's own
copy, at a path that changes with every session; the executor keeps the file it
was copied from (`dataset_source`), and the bridge accepts the copy when that
file is listed. The executor binds the dataset read-only; the bridge does not
copy it itself. Provisioning shared HECA versions is issue 92. Set
`AISCIENTIST_ATLAS_FILES` to a semicolon-separated mapping, for example
`heca/v2026.11=/shared/heca/v2026.11/HRCA_snRNA_allcells.h5ad`.
The primary dataset, or the server file it was copied from, must match a
configured path after POSIX path normalization; the matched entry supplies the
immutable release label, and `manifest.json` records a server file as
`copied_from`.
Each successful call records the label, resolved path, size and mtime in the
run's `manifest.json`, alongside the skill release and image provenance. The
bridge also records the server's package version, release tag, image digest,
schema checksum and execution route under `mcp_servers`. The
label must describe that file's actual immutable release; size and mtime are
additional identity metadata, not cryptographic checksum verification.

Inside the container `ATLAS_H5AD=$AISCIENTIST_DATASET`,
`AISCI_DATA_DIR=$AISCIENTIST_ENV_DIR` (a persistent directory within this run),
and `AISCI_EXECUTOR=inline`. Only `submit_query` requests the skill's 4 CPUs,
32 GB and 04:00:00. Registry resource overrides give all other tools 2 CPUs,
16 GB and 00:30:00, including status and list calls, which preserve the server's
state handling in a light job.
The platform supplies these resources internally, outside the tool JSON schema.
There is no nested Slurm submission or gateway fallback. Plot/report calls read the
small `query.h5ad`, and do not reload the full atlas. The CLI timeout covers the
four-hour job. The image is pinned to
`docker://ghcr.io/lijinbio/mcp-atlas-expression-exploration@sha256:725b31a8cc4f19472144bd6058d9736823718a753a3edf68b1e279f497a6fbaf`.
Image provisioning and the server's first HGNC download require deployment
network access. The HGNC table is kept in the user's tool cache on HPC3,
`envs/tool-cache/<hpc-user>/atlas-expression/` (`AISCIENTIST_TOOL_CACHE`, bound
writable): a user's first call downloads it, and later runs reuse it. When that
folder cannot be made, the table is downloaded into the run's own folder.

After every successful call, `gene_resolution.tsv`, `summary_*.tsv`, PDF/PNG
plots and `report.md` are copied to
`$AISCIENTIST_ARTIFACTS/gene_expression/<query_id>/`. The existing executor
mirrors them to the website's run artifacts and reports evidence paths.
A finished query's `query.h5ad` and the record the server finds it by go to the run's
`result/gene_expression/<query_id>/`, which comes to the server when the run ends; logs and
job state stay in work storage. Use the nine typed atlas
tools; direct `run_in_environment` calls for this skill are refused.

Tool arguments are validated against their schemas before scheduling. The Atlas
domain adapter rejects undeclared arguments; generic MCP schemas retain their
authored additional-property semantics. Execution options never come from tool
arguments. Atlas's planner alias `atlas_write_report` calls the server's
`write_report(query_id)` to produce `report.md`; it is the report step of an Atlas plan
that wants a report (see "Declared report"). The runner rechecks the skill
image at call time and retains the existing skill access policy. Server content
cannot replace the execution status, artifact list or image provenance in the
returned Atlas response.

Responses omit report Markdown and bound summary rows, reporting `rows_omitted`
and `full_table` for the complete artifact. Every path in a response names the
file in the run's results (`gene_expression/<query_id>/<file>`), never its HPC3
path. The collector also saves
`gene_expression/mcp_result.json` (replaced each call) and uses that evidence path
for other oversized responses. Stdout stays below the executor's 20,000-character
limit and is removed from the parsed tool response.

The Atlas schemas are the MCP `tools/list` of its pinned 0.0.4 release. The analysis
adapter additionally supports the seven migrated domains, including scGPT GPU jobs
and contained CPU execution for native `inprocess` declarations. Model-backed tools
use the selected session model through the guarded gateway relay; provider credentials
remain in the gateway. MCP calls use stdio, not an HTTP server transport.
