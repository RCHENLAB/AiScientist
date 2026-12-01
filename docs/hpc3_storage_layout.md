# HPC3 storage layout and cleanup

Where AiScientist keeps its files on HPC3, and what removes them: each run's folder, removed when the
run ends once its results are on the server; each session's own folder, removed when the session
ends; a sweep of what sessions left after 3 days; and, on the user's word, a Delete in the console's Storage tab and the removal of originals
whose data is now kept on the server. The inventory of the shared assets (containers, environments,
model weights) is in [`hpc3_assets.md`](hpc3_assets.md).

A run's results never depend on any of this: they are on the server before anything on HPC3 is
removed (see *What comes back to the server*). With a data root on the server, users' datasets are
kept there too ([`dataset_storage.md`](dataset_storage.md)): HPC3 holds only the copies a session's
runs read.

## The layout

HPC3 holds environments, images, model weights and one folder per session
(`gateway/hpc_layout.py`):

```
/dfs3b/ruic20_lab/software/AiScientist/   <- AISCIENTIST_HPC_SHARED_ROOT
├── envs/                     environments: openspliceai/, analysis-pydeps/ (Python packages the
│                             analysis image lacks), run-code-pkgs/ (packages run_code installs),
│                             conda-pkgs/ (the lab's conda download cache for image builds),
│                             lab/ (environments the agent asked for, one folder per recipe),
│                             tool-cache/<hpc-user>/ (what tools keep between a user's runs)
├── containers/               images (hpc3_assets.md)
├── models/                   model weights: hf/ (the Hugging Face cache), scgpt/, vlreview/
├── datasets/<slug>/<label>/  shared datasets: one read-only copy of each published version, and
│                             latest (shared_datasets.md)
└── sessions/<session-uuid>/  one session; the folder name is the session's id
    ├── manifest.json         session and account ids, HPC3 user, app version and commit, when it
    │                         started, when it is removed
    ├── app/                  the AiScientist package its jobs import, copied at the first job
    ├── scripts/              the housekeeping scripts staged from deploy/hpc3/
    ├── logs/                 their logs: sweep.log, clean.log, clean-earlier.log,
    │                         clean-run-<run_id>.log, deletes/, originals/, stageout/ (the
    │                         manifests a cleanup checks)
    ├── inputs/               copies of the server datasets its runs read (read-only to the jobs)
    ├── shell-home/           $HOME inside the agent's run_shell sandbox
    ├── downloads/            the agent's fetch_url default
    ├── jobs/<line>/          platform job files outside a run, including the CPU worker
    └── runs/<run_id>/
        ├── analysis/         work/ (checkpoints), artifacts/, result/ (the run's results)
        ├── reports/ vlreview/  platform report rendering and visual review
        └── jobs/<line>/      the run's job scripts, args/result JSON and logs
```

Native scientific workspaces are below `analysis/work/env/<skill>/<server>/<analysis_id>/`,
with task records described in *Job files*. Earlier run folders may still contain the retired
`variant/`, `phenotype/`, `scgpt/` or `corpus/` executor directories; they are historical data,
not a second scientific runtime to dispatch.

`sessions/` is group-writable with the setgid and sticky bits (3775): every lab member's session can
create its folder there, and no one can remove another's. A session folder is its HPC3 user's only
(0700), and the scripts act only on folders the user running them owns.

Never deleted automatically:

* `envs/`, `containers/`, `models/`: the built assets.
* `datasets/`: the shared datasets' published versions ([shared datasets](shared_datasets.md)).
* `/dfs3b/ruic20_lab/<ucinetid>/`: each member's personal folder.
* `$HOME/.bioagent/`: the vLLM serve job's own files, `serve.<partition>.sbatch`,
  `vllm.<jobid>.port` and `vllm.<jobid>.spec` (how the gateway finds and steers a running serve
  job), plus that job's log `$HOME/bioagent-vllm-<jobid>.log`. No other job writes to the home
  directory. A deployment with a Slurm job-name prefix (`AISCIENTIST_SLURM_JOB_PREFIX`) writes
  `<prefix>serve.<partition>.sbatch` instead, so two sites never submit each other's script.
* a run's `result/` that is not yet on the server (*The sweep*).

### Folders of the earlier layout

Before session folders, each user had `Temp/<ucinetid>/` (process files, by kind and run),
`uploads/<ucinetid>/`, `pysrc/<ucinetid>/` (the synced source) and `bin/<ucinetid>/` (the scripts
and their logs), and the root held `pkgs/` and `pydeps/`. Nothing new is written to them, except
the uploads of a deployment without a data root. What is left goes this way:

| Folder | What happens to it |
|---|---|
| `Temp/<ucinetid>/` | A run started before the change keeps its folders there: continued later, it finds its checkpoints (`app._resolve_run_home`). The next connect brings the results of its ended runs home and removes them; the sweep removes the rest by age, keeping results. Once empty, the sweep removes the folder. |
| `pysrc/<ucinetid>/`, `bin/<ucinetid>/` | Read by jobs submitted before the change. The sweep removes them once `Temp/<ucinetid>` is empty, and only when none of the user's AiScientist jobs (the model server and the CPU worker aside) is queued or running. |
| `uploads/<ucinetid>/` | Datasets that lived only on HPC3 are copied to the server at their owner's connect; the originals go only through the Storage tab's two steps (*Originals of datasets kept on the server*). The sweep removes the folder once nothing but empty folders is left in it. |
| `pkgs/`, `pydeps/`, `hf/`, `scgpt_model/`, `vlreview_model/` | Moved under `envs/` and `models/` by hand, once (the cutover); the code reads only the new places. |

## What comes back to the server

A run on HPC3 writes three kinds of files, and only the first two are results:

| Files | What they are | When they come back |
|---|---|---|
| `runs/<run_id>/analysis/artifacts/` | the report, figures, tables and the run's record | after every step, to `<AISCIENTIST_RESULTS_DIR>/<owner>/<run_id>/artifacts/`; the run is published from that copy |
| `runs/<run_id>/analysis/result/` | what the run hands on that is too large for the bundle: the processed dataset (`<input>.processed.<time>.<run>.h5ad` and its `.json` record) and CellQC's result folder | when the run ends (for a run that failed or was stopped, when its session ends), every file under `result/`, to `<AISCIENTIST_RESULTS_DIR>/<owner>/<run_id>/result/` |
| everything else | `work/` (the AnnData checkpoints each step reads from the one before), the copies of the inputs, the synced source, job scripts and their args/result JSON, the shell's home and downloads | never |

The run's job logs (`*.out`, `*.err` and `*.log` of each of its jobs, up to 20 MB each) come back
with the results, to `<run_id>/logs/hpc3/<job line>/`, so a failure can still be read after the
HPC3 folder is gone. They are not results: a log that cannot be copied is reported and does not
keep the folder.

How a result is brought home (`gateway/stage_out.py`):

1. Each file is copied through the transfer host into a `.part` file that resumes after an
   interruption, and must arrive at the size HPC3 lists. A result the user already saved to their
   data ("Save to my data") is not copied again when its saved copy still has that size.
2. The SHA-256 of every server copy is written to `<run_id>/stage_out.json`, with its size and path.
3. The run's records of what it hands on (`artifacts/data/result_dataset*.json`,
   `cellqc_result.json`) are pointed at the server copy (`location: gateway`), and the run's result
   metadata says the outputs are kept with the run on the server. "Save to my data" then works as
   for a run that computed on the server.
4. The removal on HPC3 gets the manifest and hashes each HPC3 file again on a compute node: a run
   folder is removed only when every file under its `result/` is in the manifest with the same size
   and checksum (see *When a run ends* and *When a session disconnects*).

A result brought home stays with its run on the server until the run is deleted (**Runs →
Delete**). It is not removed after `AISCIENTIST_CHECKPOINT_TTL_DAYS` like the `result/` of a run that
computed on the server.

## Job files

Each outer platform job has its sbatch script, arguments/result JSON and Slurm/stderr logs in the
run's `jobs/<line>/`, so concurrent runs do not share job files. Jobs with no run use the session
root. Native MCP packages additionally keep their own durable task requests, state and results
under the run-local skill environment; these inner task records are distinct from the outer
platform Slurm files.

| Job line | Directory |
|---|---|
| platform staging, CodeAct analysis and image pulls | `runs/<run_id>/jobs/analysis/` |
| `run_code` snippets | `runs/<run_id>/jobs/runcode/` |
| native scientific MCP tools | `runs/<run_id>/analysis/work/env/<skill>/<server>/<analysis_id>/jobs/<task_id>/` contains immutable task requests and durable status/results; complete exported responses are task-specific under `artifacts/mcp/` |
| report rendering (pandoc / xelatex), including the staged `render_<n>.tgz` | `runs/<run_id>/jobs/report/` |
| the session's CPU worker (holder script, log, heartbeat) | `jobs/worker/` |
| scGPT annotation | native MCP task workspace; exported predictions in the run's `artifacts/data/` and `artifacts/mcp/scgpt-annotation/` |
| render review | beside its output: `runs/<run_id>/vlreview/pass<n>/out/` |

The gateway takes the outer platform job directories from `app._scratch_dir`; those job classes
have no default directory and fail if their line names none. Native task directories are derived
inside the server from its confined `AISCI_DATA_DIR`, server name, analysis ID and task ID. The paths are absolute on purpose. Slurm does not expand `$HOME` in
`#SBATCH --output`, so a path with a shell variable in it is created as written.

## A run's folder across sessions

A run's folders are in the session that started it (`runs/<run_id>/`), and the run's folder on
the server records where (`hpc3_home.json`). A run continued in a later session keeps using that
folder while it exists: continuing from a middle step reads the checkpoints there. A run started
before session folders keeps its `Temp/<ucinetid>/<kind>/<run_id>/` folders the same way. For ordinary new execution, when the
folder is gone, the run starts again in the current session's folder. Explicit completed-task
status recovery instead refuses a missing original RunHome, so it cannot query a different
empty task namespace. The gateway decides this
once per run and session, with one `test -d` (`app._resolve_run_home`).

## When a run ends

A run that finishes with its reply (`done` or `incomplete`, a RetiGene curation, a literature
search) has its results brought home at once and its folder removed, while the session goes on
(`app._release_finished_run`): the same copy, check and removal as at a disconnect, for that run
alone. Its records then name the server copies, so a later message of the chat that continues from
it reads the processed dataset from the server (copied to HPC3 again when a step there needs it).
An atlas query it computed is kept in its `result/gene_expression/<query_id>/`, with the record the
server finds it by in a hidden `.query/` that the report folder leaves out, and a follow-up that names the query copies that folder back into its own run
(`atlas_expression.restore_earlier_query`, over SFTP) instead of computing it again.

The folder stays, for the session's end, when a run in flight continues from it (also one that
started while the results were being copied), when "Save to my data" is copying one of its
results, when the copy failed, or when it is an earlier session's folder. A run that failed or was
stopped keeps its folder until the session ends: "continue" resumes it from its checkpoints. The
removal is a batch job like a disconnect's (log `logs/clean-run-<run_id>.log`).
`AISCIENTIST_RELEASE_FINISHED_RUNS=0` leaves every run to the session's end.

## When a session disconnects

The sweep removes by age, and only when the same user connects again. A disconnect removes by
owner: what this session alone left on HPC3, once its results are on the server.

1. The session's state becomes `staging-out`, and each run it would remove has its results brought
   home (*What comes back to the server*). Copying a large result takes minutes, so the reply to the
   disconnect does not wait: the console says the results are being copied, and the gateway keeps
   the SSH session until the cleanup is queued. **My account → Storage → Sessions** shows how it
   ends.
2. A run whose copy failed is not removed: the session ends `failed`, and the next connect tries
   again.
3. The cleanup job is queued with each run's manifest (`logs/stageout/<tag>/<run_id>.tsv`). For a
   run whose folders hold a `result/` with any file in it, the script hashes every file there again
   and removes the run only when all of them match. A run without a manifest, or with a file that
   differs or is not listed, is kept whole and named on a `KEPT` line of the log, and the job exits
   3, so Slurm records it `FAILED` and the session's record says why at the next connect.

| Removed at disconnect | Why it is safe |
|---|---|
| `runs/<run_id>/` of every run this session started or resumed, wherever it lives | its results are on the server and checked; what goes is the working copy |
| the session folder's `app/`, `scripts/`, `inputs/`, `shell-home/`, `downloads/`, `jobs/` | `inputs/` is a copy of data that lives on the server (the next session copies it again); the rest is machinery |
| `uploads/<ucinetid>/server-data/` | copies of server data left by earlier versions of AiScientist; nothing reads them |

The session folder keeps `logs/` (with this job's log) and `manifest.json`, a few kilobytes, until
the sweep removes them.

`deploy/hpc3/aiscientist_session_clean.sh`, staged to the session's `scripts/session_clean.sh` at
connect. `/api/disconnect` submits it as one `sbatch --wrap` on the `standard` partition (job
`aiscientist-sessionclean-<ucinetid>`, log `logs/clean.log`); the job copies the script to the
node's scratch first, since it removes the folder it was staged in. It makes each folder writable
by its owner before removing it, as the sweep does: `app/` is a copy of an installed release,
whose folders are read-only. The gateway decides the targets
(`app._session_cleanup_targets`) and the script removes exactly those: it never lists a directory to
choose what to delete, and it acts only on folders its user owns. `tests/test_session_cleanup.py`
and `tests/test_hpc_sessions_layout.py` run the script against a real directory tree.

What a disconnect does **not** remove:

* **A run that is still executing**, and the earlier run a continuing run reads its dataset from.
  While one of its runs executes, the session's folder (its `app/` and `inputs/` are in use) is
  left to the sweep too.
* **A run another live session also knows** (the same run resumed from a second device).
* **Anything of another session.** Server data is copied per session for this reason: two sessions
  bound to the same folder each have their own copy, so one ending cannot take the other's files.
* **Uploads and saved results kept here.** A dataset uploaded to `uploads/`, and anything "Save to
  my data" moved into the user's personal folder (without a data root), is never a target. With a
  data root, "Save to my data" copies the result to the server instead.
* **A run whose results are not safely on the server.** When "Save to my data" is still copying a
  run's result home, or a copy failed and was not made again, that run's folder is not named to
  the cleanup. The console says so, the session ends as `failed`, and the next connect copies the
  results and removes the folder.

What it costs: after a disconnect a run can no longer be continued from a **middle** step. Its
processed dataset and CellQC result folder are kept with the run on the server, with the report,
figures and tables.

Why a middle step and not the rest: continuing from step *k* reads the AnnData checkpoint that step
*k-1* wrote (`analysis/work/adata_*.h5ad`, hundreds of MB to several GB). Those exist only on HPC3:
the server receives a run's `artifacts/` and removes its own `work/` when the report is written, so
there is nothing on the server to copy back. What the server does hold is the input: a run resumed
in a later session (from its first step, or an interrupted run) has its server-side datasets copied
into that session again and its stored paths repointed (`app._restage_server_data`). To carry a
finished analysis across sessions, save the processed dataset ("Save to my data", or the run option
that saves it at completion): a later message then starts a new run from it and skips the steps
already done.

### At the next connect

Closing the browser tab, a gateway restart, or a dropped connection run no cleanup: the run may
still be executing, and an interrupted run is resumed from these very files. The account's next
connect looks for what such sessions left (`app._recover_earlier_runs`), in a worker thread beside
the login:

* It lists the run folders of the account's HPC3 user, in the session folders it owns and in
  `Temp/<ucinetid>/analysis/`, and takes each run that is a run of this account (its folder is in
  the account's results), has ended on the server (`done`, `incomplete`, `failed`, `cancelled` or
  `error`), and is not held by a live or ending session.
* An `interrupted` run is left alone: it may still be continued from the middle, which needs its
  checkpoints. So is a folder of another account or another deployment sharing the HPC3 account.
* It also takes the folders of the account's sessions that ended (their records), to clear them as
  a disconnect would.
* Nothing is done while one of the account's AiScientist jobs is queued or running on HPC3 (its
  model server and CPU worker aside), since it could be writing into such a folder; the next
  connect tries again.
* Each run's results come home as at a disconnect (the transfers are labelled "an earlier
  session"), and one cleanup job with their manifests removes the folders (log
  `logs/clean-earlier.log` of the current session).

## The sweep

`deploy/hpc3/aiscientist_temp_gc.sh`, staged to the session's `scripts/temp_gc.sh`.

It runs as a Slurm batch job, never on a login node. The gateway's login-node session runs one
`sbatch --wrap`; the `find` and `rm` happen on a compute node in the `standard` partition
(1 CPU, 2 G, 30 min cap).

**Session folders.** Only the folders the user owns, and never one of the user's live sessions
(the gateway names them with `--keep-session`). A folder is swept only when nothing in it has
changed for `--ttl-days`, so a long-running job, which keeps writing, is never swept out from under
itself. A cold folder loses its `app/`, `scripts/`, `inputs/`, `shell-home/`, `downloads/` and
`jobs/`, and each of its runs: a run without results goes whole, a run with results keeps each
`result/` and loses the rest (`held`). Once nothing but `logs/` and `manifest.json` is left, the
folder goes.

**`Temp/<user>` of the earlier layout.** A **unit** is one `Temp/<user>/<kind>/<entry>` directory:
a run directory such as `analysis/<run_id>`, or one job line's directory such as `scratch/runcode`.
A unit is deleted only when its entire subtree has gone untouched for `--ttl-days`, and a cold unit
with a `result/` that holds a file keeps it and loses the rest. With `--retire-legacy` (the gateway
passes it when none of the user's AiScientist jobs is queued or running), an empty `Temp/<user>`
goes, and with it `pysrc/<user>` and `bin/<user>`, and `uploads/<user>` when it holds no file.

The sweep never removes a run's results: the owner's next connect brings them home and removes the
folder (*At the next connect*). The log says `held until copied to the server`, and `GC_RESULT`
counts `removed`, `kept`, `held` and `retired`.

Guards, enforced by the script and covered by `tests/test_hpc_temp_gc.py` and
`tests/test_hpc_sessions_layout.py`:

* `--root` must be absolute, contain no `..`, and not be `/`; only `<root>/sessions` and
  `<root>/Temp` are walked.
* `--ttl-days` must be a non-negative integer; `0` disables the sweep and exits 0.
* `--user` must be a bare account name. The gateway always passes the logged-in user, so a session
  sweeps only its own `Temp` subtree, and session folders are always only the caller's own.
* `--dry-run` prints and removes nothing.

The sweep is asynchronous, so the console reports what the previous sweep of the session deleted,
read from its job log (`logs/sweep.log`).

### When the sweep runs

1. **At every connect**: `app._prepare_shared_storage` creates the session's folder and submits it.
2. **Every 6 hours for a live session**: `app._hpc_temp_gc_loop`.

`scrontab` is disabled on HPC3, and nothing sweeps for a member who no longer connects: their
session folders stay until they connect again or remove them.

## The session's CPU worker

The agent's shell tools (`run_shell`, `fetch_url`, `install_package`) and the import check before a
`run_code` snippet run as `srun` steps on one CPU job per HPC3 user, `aiscientist-worker-<ucinetid>`
(4 CPU, 16 G, `standard`, charged to the lab's account; only with `AISCIENTIST_WORKER_NODE=1`). The
analysis steps do not use it: each of them submits its own job, sized for that step. The worker is
requested on the first shell command and held only while the agent uses it.

| The worker ends when | Done by |
|---|---|
| 15 minutes pass without a command (`AISCIENTIST_WORKER_IDLE_TIMEOUT_S`, at least 60) | the gateway (`scancel`) |
| the session disconnects, the user logs out, the server stops, or "Stop my GPU job" is pressed | the gateway (`scancel`) |
| the user's next session starts and nothing is using it | the gateway (`scancel`) |
| its heartbeat goes 5 minutes past the idle timeout without a touch (the gateway crashed or restarted) | the job itself |
| 8 hours pass (`AISCIENTIST_WORKER_TIME_LIMIT`) | Slurm |

### What the agent may write

The agent writes only in the user's own folders here: the session's folder, and the user's
`Temp/<ucinetid>/` and `uploads/<ucinetid>/` of the earlier layout.
Nothing outside them, including `$HOME`, the member's personal folder `/dfs3b/ruic20_lab/<ucinetid>/`,
other members' folders and the shared assets, can be written, moved or deleted by the agent, and
the user is not asked to make an exception: `run_shell` and `fetch_url` refuse such a command before it runs.
Deleting or moving data inside the user's own folders still asks the user first.

`run_shell` runs inside Apptainer on the worker (`hpc/shell.py`, `ShellSandbox`):
`apptainer exec --containall --no-mount bind-paths` in `<root>/containers/rockylinux_9.7.20251123.sif`.
- Mounted read-write: only those folders. `HOME` inside is the session's `shell-home/`.
- Mounted read-only: the session's other readable areas (`$HOME` among them), plus RCIC's software
  (`/opt/apps`, `/opt/rcic`) and the host's `/usr`, so `module load R/4.5.2` or
  `module load samtools/1.15.1` works as on the node. `find_software` finds the module for a
  program (see `docs/byo_api_key_and_hpc_shell.md`).
- Network as for `run_code` (`AISCIENTIST_SANDBOX_NETWORK`).

The image is pulled on the worker on first use. `AISCIENTIST_SHELL_SANDBOX=0` runs `run_shell` bare
with only the textual write check; it is an emergency switch, not a boundary.

### Software the agent asks for: lab environments

When a step needs software that neither run_code's image nor an HPC3 module has, the agent writes a
recipe with `request_environment` (`hpc/environments.py`): pinned conda packages from conda-forge and
bioconda, pip packages (PyPI, or a GitHub, GitLab, Bitbucket or Codeberg repository at a tag or
commit), R packages (`cran:<name>==<version>`, `bioc:<name>`, `github:<owner>/<repo>@<tag or commit>`,
on a pinned `r-base`), and a build script for software released only as source. A branch name is
refused. A container image (`docker://` from quay.io, ghcr.io or docker.io, at a tag other than
`latest`) can be asked for instead.

- **Approval.** The user approves the recipe on the console's card, which lists every package and the
  whole build script. `AISCIENTIST_ENV_APPROVAL=auto` builds without asking.
- **Build.** One Slurm batch job on a compute node (8 CPUs, 32 GB, 4 hours). Every install command
  runs in `<root>/containers/micromamba_2.9.0-debian12-slim.sif` (pulled on first use) with
  `--containall --no-mount bind-paths`: writable are only the new environment and the job's local
  scratch, and the network is on. The environment is built at its final path
  (`<root>/envs/lab/<name>-<hash>/`, through a staging folder in `envs/lab/.staging/` bound there).
  An image environment is pulled into `<root>/containers/` instead.
- **Check.** What the recipe `provides` (commands, `R:<package>`, `py:<module>`) is run with the
  environment read-only and the network off. Nothing is published if a check fails or the
  environment is over `AISCIENTIST_ENV_MAX_GB`.
- **Publish.** One `mv -T` of the staging folder. The folder name ends in a hash of the recipe, so a
  recipe is built once: a later request for it, by any lab member, gets the existing environment with
  no card. `<name>-<hash>/.aiscientist/` holds `record.json` (recipe, reason, who asked and approved,
  run, Slurm job, size), `lock.txt` (every conda package with its URL and md5), `pip-freeze.txt`,
  `r-packages.tsv` (with GitHub commits) and the recipe files.
- **Use.** `run_shell`, `run_code` and `run_in_environment` take `environment=<id>`: the folder is
  mounted read-only and its `bin/` comes first on `PATH`. A `run_code` snippet still runs on the
  image's own Python. `find_software` lists the environments that provide a program or package.

`envs/lab/`, like `envs/` and `containers/`, is group-writable, setgid and sticky (3775; *Permissions
of the shared root*): any member's build can publish an environment or pull an image, and only its
owner can remove it.

The heartbeat is the session's `jobs/worker/aiscientist-worker-<ucinetid>-<jobid>.alive`; a new
session looks for it in all of the user's session folders before it cancels a holder nothing uses. A command refreshes
it when it starts, every minute while it runs and when it ends, so a long command keeps its node.
The next shell command after a release requests a new worker.

## What the console shows of a session

Each session has a state, kept by the gateway (`gateway/session_state.py`) and pushed to the
console as it changes:

| State | While |
|---|---|
| `open` | connected, nothing being copied or run |
| `staging-in` | a run's inputs are being copied from the server to the session's `inputs/` |
| `running` | a run is executing |
| `staging-out` | something is being copied from HPC3 to the server: a run's results at the session's end or at the next connect, a result being saved, a dataset kept only on HPC3 being moved home |
| `cleaning-up` | the session ended and its cleanup job is queued |
| `closed` | the session ended and nothing of it is left to remove, or its cleanup job finished |
| `failed` | a result's copy home failed and was not made again (its run folder is kept), the cleanup kept a run whose results did not match their copy on the server, or the cleanup could not be queued or did not finish |

While several apply, the first in the order staging-out, staging-in, running, failed is shown.
Every copy is listed with its files and bytes as it goes, and with the reason when it fails; a
failed copy to HPC3 fails its run but leaves the session usable. The top bar shows the state while
data moves or something failed; the connection card and the Storage tab show the details.

The Storage tab (**My account → Storage**) also lists the account's last 20 sessions and how each
ended, kept in
`<AISCIENTIST_RESULTS_DIR>/<owner>/.sessions.json`. A session that ended without a disconnect is
listed as ended, its files left to the sweep. A queued cleanup is settled at the user's next
connect: one `sacct` gives its job's end state, and the last cleanup log (`CLEAN_JOB` and
`CLEAN_RESULT` lines) how many folders it removed.

## The Storage tab and its Delete

**My account → Storage** has two parts. *On the server* lists the account's datasets (with their
recorded size) and each run's folder (measured on disk), largest first, with the same Delete as
**Files** and **Runs**; it needs no HPC3 session (`GET /api/storage/server`). *On HPC3* lists, while
connected, the user's own folders area by area: this session's folder (its parts, and each of its
runs), the folders the user's earlier sessions left, what is left of `Temp/<ucinetid>/` (by run),
`uploads/<ucinetid>/` and the personal lab folder `/dfs3b/ruic20_lab/<ucinetid>/` (folded, since
it holds the member's own files too), all but the first only while they hold something. Each entry
has its size and newest change from `du -sk --time`; an earlier session's folder and a `Temp/`
entry also show the day the sweep may remove them (that change plus `AISCIENTIST_TEMP_TTL_DAYS`). Above them is the lab's group quota from
`dfsquotas <ucinetid> dfs3b`, which RCIC reports for the whole group only.

The folders are read on a thread of the gateway, the small areas and the quota first and the
personal lab folder last (a member's own folder can take 15 s or more to measure). The request
waits up to 8 s, then answers 202 with what has been read; a folder still being measured says so,
and the tab asks again every 3 s until the listing is whole. A folder HPC3 cannot measure within
5 minutes says that instead. A listing read in the last 30 s is answered from memory; Refresh, and
the end of a deletion, read the folders again.

A Delete removes one HPC3 entry, as a Slurm job of
`deploy/hpc3/aiscientist_storage_delete.sh` on the `standard` partition
(`aiscientist-delete-<ucinetid>`, 1 CPU, 2 G, 2 hours), never a command on a login node:

1. `POST /api/storage/delete` checks the path (a clean absolute path strictly inside one of those
   folders: never an area itself, never another member's, never the folder of the session in use,
   no `..`), stages the script to the session's `scripts/storage_delete.sh` at its first deletion,
   submits the job through the compute backend and answers at once with its id. A path already
   being deleted is refused.
2. The tab shows the entry as queued and asks `GET /api/storage/{connection_id}/deletes` every
   8 seconds while it is open: one `sacct` for the session's queued deletions, and the log of each
   that ended (the session's `logs/deletes/<id>.log`). When one has ended, the tab reads the folders
   again; the console says whether the entry was deleted or why not.

The script checks the path again and refuses to run outside a Slurm job. It skips a path outside
the user's own folders (a session folder counts only when the user owns it) or with a symbolic link
anywhere above it (the physical folder must be the
one named), removes an entry that is itself a link as a link, never what it points to, and
`rm -rf` removes the links inside a folder without following them. `tests/test_storage_delete.py`
runs the script against a real directory tree. A mock session deletes at once.

## Originals of datasets kept on the server

When a dataset that lived only on HPC3 is copied to the server, its HPC3 original stays, and the
server copy's `source.json` names it ([`dataset_storage.md`](dataset_storage.md)). The Storage tab
removes such originals in two explicit steps, each a Slurm job of
`deploy/hpc3/aiscientist_remove_originals.sh` on the `standard` partition
(`aiscientist-originals-<ucinetid>`, 1 CPU, 2 G, 1 hour), never a command on a login node:

1. **Check** (`POST /api/hpc-originals/check`). The gateway reads every `source.json` of the account
   and leaves out, with the reason shown: an original outside `uploads/<ucinetid>/` (another
   member's, the shared assets, the uploads folder itself), one copied by another HPC3 account, one
   whose server copy is missing or smaller than recorded or is no longer what the dataset reads,
   one a dataset still reads on HPC3, and, unless the deployment sets
   `AISCIENTIST_REMOVE_PERSONAL_ORIGINALS=1`, anything in the personal lab folder
   (`/dfs3b/ruic20_lab/<ucinetid>/`, where earlier results and uploads went). The rest goes to a
   dry-run job that checks each original on HPC3 and removes nothing.
2. **Remove** (`POST /api/hpc-originals/remove`), after the user confirms. Allowed only once the
   dry run finished, within a day of it, and while no run of the session is executing. It takes only
   the originals the dry run would remove that are still unchanged candidates, and the job checks
   each one again before removing it.

The script removes an original only when it is strictly inside the user's uploads folder (or, with
`--personal`, inside the personal folder of that same user), its path has no `..` and no symbolic
link anywhere, a folder holds no link and no hidden file (neither was copied to the server), and its
size on HPC3 equals the server copy's. Anything else is skipped with the reason. It refuses to run
outside a Slurm job. When the removal finishes, each removed original is recorded in its dataset's
`source.json` (`hpc3_removed`), and the next check no longer lists it. Opening the Storage tab, and
every new Check, first settles each earlier plan whose job has not been settled yet, not only the newest
one. An original a job finds already gone (`not there`) is recorded the same way
(`hpc3_removed.found_missing`), but only while its server copy is complete. What each job was given and
what it said stay in the session's `logs/originals/` (the plan keeps their paths, so a Remove in a
later session settles a Check of an earlier one). `tests/test_hpc_originals.py` runs the script
against a real directory tree.

## What still touches a login node

The sweep, the session cleanup, the Storage tab's Delete and the removal of originals run no
`find`, no `rm` and no bulk transfer on a login node: each is a Slurm job, and their scripts are
staged through `access-hpc3.rcic.uci.edu`. What they still run on a login node: `mkdir`, `chmod`
and `test -d` (a job cannot be submitted before its directories exist), the `sbatch` itself,
`sacct` for a job's end state, and the reading of a job's log. The Storage tab's listing runs
`du -sk` and `dfsquotas` there.

Other removals still run on a login node over the SSH session:

* the dataset list's Delete of a dataset kept on HPC3 (`rm -rf` of its folder), and of the
  session's HPC3 copy of a dataset kept on the server;
* cancelling an upload to HPC3 (`rm -rf` of `uploads/<ucinetid>/temp/<folder>`), and `rm -f` of an
  upload's file on HPC3 when its copy fails its check or is cancelled;
* the unpacking of the session's `app/` at its first job (`tar xzf` of the packed source).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AISCIENTIST_HPC_SHARED_ROOT` | `/dfs3b/ruic20_lab/software/AiScientist` | the shared root |
| `AISCIENTIST_TEMP_TTL_DAYS` | `3` | age after which an untouched session folder (or `Temp/` unit) is swept, results kept; `0` disables the sweep |
| `AISCIENTIST_SESSION_CLEANUP` | `1` | bring a session's results home and remove its folder when it disconnects, and those of earlier sessions at the next connect; `0` leaves them to the sweep, which keeps each run's `result/` |
| `AISCIENTIST_RELEASE_FINISHED_RUNS` | `1` | bring a finished run's results home and remove its folder when the run ends; `0` leaves it to the session's end |
| `AISCIENTIST_HPC_PYDEPS` | unset | `envs/analysis-pydeps`, added to the analysis jobs' import path |
| `AISCIENTIST_LAB_ENVIRONMENTS` | `1` | offer `request_environment` and `environment=`; `0` turns lab environments off |
| `AISCIENTIST_ENV_APPROVAL` | `ask` | `ask`: a card for each new environment; `auto`: build without asking |
| `AISCIENTIST_ENV_MAX_GB` | `10` | the largest environment that is published |
| `AISCIENTIST_ENV_STARTUP_TIMEOUT_S` | `600` | how long a build job waits in the queue per attempt |
| `AISCIENTIST_HF_HOME`, `AISCIENTIST_SCGPT_MODEL_DIR`, `AISCIENTIST_VLREVIEW_MODEL_DIR` | `models/hf`, `models/scgpt`, `models/vlreview` under the root | the model weights |
| `AISCIENTIST_REMOVE_PERSONAL_ORIGINALS` | off | let the Storage tab also remove originals in the personal lab folder |

## Permissions of the shared root

The root is `drwxrwsr-x` (2775, setgid). `sessions/`, `envs/`, `envs/lab/` and `containers/` are
`drwxrwsr-t` (3775: group-writable, setgid, sticky), so any lab member's session can create its
folder, build a lab environment or pull an image, and only the owner of a folder or file can remove
it; each session folder is 0700 (`hpc_gc.ensure_shared_dirs`). `models/` is `drwxr-sr-x` (2755):
model weights are installed by its owner. `/dfs3b/ruic20_lab` itself is not group-writable, which is why the
root is under `software/`. To move it, someone with `ruic20` rights creates the new directory and
`AISCIENTIST_HPC_SHARED_ROOT` points to it; no code changes.
