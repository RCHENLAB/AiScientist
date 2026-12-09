"""Planner bridge to the pinned atlas MCP image, through run_in_environment.

No MCP/scanpy dependencies run in the gateway. The image's one-shot stdio client
owns gene resolution and analysis; the existing executor owns Slurm and transfers.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from pathlib import Path
from typing import Any, Callable

from .mcp_bridge import READ_RESULT, PreparedCall

SKILL = "explore-atlas-expression-with-aiscientist-mcp"

# Runs in the pinned image, where the attached file is mounted. The Atlas server (0.0.5)
# reads ATLAS_OBS_COLS by position -- class, cell type, region, donor. Cell type and donor are
# required; class and region may be left empty, and the server then leaves out the tables and dot
# plot that need them and says so. A role gets a column only when one is named or hinted for it, or,
# for the two required roles, by category count; never a column with one value, which groups nothing
# (Lens_scRNA's `dataset`, its class until 0.0.5). Only HDF5 keys and category lists are read, never
# the expression matrix or the per-cell values.
OBS_COLUMNS = '''import os
import sys
import h5py

ROLES = (
    ("class", ("majorclass", "major_class", "cell_class", "cellclass", "broad_cell_type",
               "broad_celltype", "class", "cell_category", "lineage"),
     ("class", "major", "broad", "lineage", "compartment"), None),
    ("cell type", ("celltype", "cell_type", "cell_type_annotation", "celltype_annotation",
                   "cell_subtype", "subtype", "subclass", "annotation", "cell_annotation"),
     ("type", "subclass", "annot", "cluster", "label"), "many"),
    ("region", ("tissue", "region", "tissue_region", "anatomical_region", "location", "site",
                "organ"),
     ("tissue", "region", "anatom", "location", "site", "organ"), None),
    ("donor", ("donor", "donor_id", "donorid", "subject", "subject_id", "individual",
               "patient", "patient_id", "sampleid", "sample_id", "sample"),
     ("donor", "subject", "individual", "patient", "sample", "library", "batch"), "many"),
)
CELL_ROLES = ("class", "cell type", "region")


def normalized(name):
    return "".join(c for c in name.casefold() if c.isalnum())


# Columns about the donor or the sample, never about a cell. Step 3 never gives one
# of them to the cell type: HRCA_scRNA has no cell-type column, and without this
# rule its 51 sample ids became the cell types. Nor a column about how the sample
# was sequenced.
SAMPLE_HINTS = ("donor", "subject", "individual", "patient", "sample", "library", "batch")
DEMOGRAPHICS = {"age", "ageyear", "agegroup", "sex", "gender", "race", "ethnicity"}
TECHNICAL = {"dataset", "datasetid", "study", "technology", "tech", "chemistry", "assay", "platform",
             "protocol", "kit"}


def about_cells(name):
    name = normalized(name)
    return (name not in DEMOGRAPHICS and name not in TECHNICAL
            and not any(hint in name for hint in SAMPLE_HINTS))


def text(value):
    return value.decode() if isinstance(value, bytes) else str(value)


path = os.environ["AISCIENTIST_DATASET"]
with h5py.File(path, "r") as atlas:
    obs = atlas["obs"]
    sizes = {}  # column -> number of categories; None for plain text columns
    if isinstance(obs, h5py.Dataset):  # AnnData < 0.7: one compound table
        index = text(obs.attrs.get("_index", "index"))
        for name in obs.dtype.names or ():
            if name != index:
                sizes[name] = None
    else:
        index = text(obs.attrs.get("_index", "_index"))
        legacy = obs.get("__categories")
        for name, item in obs.items():
            if name == index or name.startswith("_"):
                continue
            if isinstance(item, h5py.Group) and "categories" in item:
                sizes[name] = len(item["categories"])
            elif legacy is not None and name in legacy:
                sizes[name] = len(legacy[name])
            elif isinstance(item, h5py.Dataset) and item.dtype.kind in "OSU":
                sizes[name] = None

columns = list(sizes)
lookup = {}
for name in columns:
    lookup.setdefault(normalized(name), name)
chosen = {}


def free(role, column):
    # A column groups cells only with two values or more; a text column's count is unknown.
    return (column is not None and column not in chosen.values()
            and (role not in CELL_ROLES or sizes[column] != 1))


# 1. a column named for the role
for role, aliases, _, _ in ROLES:
    for alias in aliases:
        column = lookup.get(normalized(alias))
        if free(role, column):
            chosen[role] = column
            break
# 2. a column whose name hints at the role
for role, _, hints, _ in ROLES:
    if role not in chosen:
        for hint in hints:
            column = next((c for c in columns if hint in normalized(c) and free(role, c)), None)
            if column is not None:
                chosen[role] = column
                break
# 3. the required roles from any other annotation, the most categories first (text
#    columns of unknown size count as many): any annotation about cells for the cell
#    type, any column left for the donor. Class and region stay empty: an unnamed
#    column is no evidence of either, and the server leaves out what needs them.
for role, _, _, size in ROLES:
    if role not in chosen and size == "many":
        left = [c for c in columns if free(role, c) and (role == "donor" or about_cells(c))]
        if left:
            chosen[role] = max(left, key=lambda c: float("inf") if sizes[c] is None else sizes[c])

roles = [role for role, _, _, _ in ROLES]
needed = [role for role, _, _, size in ROLES if size == "many" and role not in chosen]
if needed:
    sys.exit(f"{os.path.basename(path)} has {len(columns)} text or category observation "
             f"column(s) ({', '.join(columns) or 'none'}); none of them can be the "
             f"{' or the '.join(needed)}, which the Atlas server needs")
print("atlas observation columns: " + ", ".join(
    f"{r}={chosen[r]}" if r in chosen else f"{r}=(none: left out)" for r in roles), file=sys.stderr)
print(",".join(chosen.get(r, "") for r in roles))
'''

# Runs inside the image after a successful CLI call. Checkpoints stay in work/;
# only deliverables enter artifacts/, which the executor mirrors to the website.
COLLECT = READ_RESULT + '''import shutil
root = Path(os.environ["AISCI_DATA_DIR"]) / "atlas-expression-exploration"
dest = Path(os.environ["AISCIENTIST_ARTIFACTS"]) / "gene_expression"
# The server answers with absolute HPC3 paths. Name each by where the run's results keep it
# (gene_expression/<query_id>/<file>), so no server path reaches the model or the website.
roots = sorted({str(root), str(root.resolve())}, key=len, reverse=True)
def shown(value):
    if isinstance(value, dict):
        return {k: shown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shown(v) for v in value]
    if isinstance(value, str):
        for r in roots:
            if value == r:
                return "gene_expression"
            if value.startswith(r + "/"):
                return "gene_expression/" + value[len(r) + 1:]
    return value
result = shown(result)
for state in root.glob("*/state.json"):
    query = state.parent
    for pattern in ("gene_resolution.tsv", "summary_*.tsv", "*.pdf", "*.png", "report.md"):
        for source in query.glob(pattern):
            if source.is_file() and not source.is_symlink():
                target = dest / query.name / source.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
# The per-cell counts of a finished query (query.h5ad) are a result of the run. They go to the run's
# result/ folder beside work/ and artifacts/, which comes to the server with CellQC's matrices when the
# run ends; artifacts/ is copied after every call and is no place for a file of gigabytes. A hard
# link where the file system allows one, else a copy, through a hidden name. A query an earlier run of
# this chat computed (linked in by the gateway, marked .linked-from-<run>) is that run's result.
def finished(query):
    try:
        return json.loads((query / "done.json").read_text()).get("state") == "COMPLETED"
    except (OSError, ValueError, AttributeError):
        return False
def same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False
artifacts = Path(os.environ["AISCIENTIST_ARTIFACTS"])
results = artifacts.parent / "result"
work = os.environ.get("AISCIENTIST_WORK", "")
linked = {mark.parent.name: mark.name[len(".linked-from-"):] for mark in root.glob("*/.linked-from-*")}
# With the counts, the files the server needs to find the query again (its record, its state and the
# tables it reads), in a hidden .query/ beside them: they come to the server with result/ (hidden files
# included), the report folder leaves them out (state.json names HPC3 paths, the tables are in
# artifacts/ already), and a later run of the chat gets the query back from there once the run's folder
# on HPC3 is removed (link_earlier_query), instead of computing it again.
RECORD = ("state.json", "done.json", "gene_resolution.tsv", "summary_*.tsv")
def keep(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name("." + target.name + ".part")
    if part.exists():
        part.unlink()
    try:
        os.link(source, part)
    except OSError:
        shutil.copy2(source, part)
    os.replace(part, target)
kept = {}
if work and Path(work).parent == artifacts.parent and results.is_dir() and not results.is_symlink():
    for state in root.glob("*/state.json"):
        query = state.parent
        if query.is_symlink() or query.name in linked:
            continue
        source = query / "query.h5ad"
        target = results / "gene_expression" / query.name / "query.h5ad"
        shared = target.is_file() and same_file(source, target)
        if not (finished(query) and source.is_file() and not source.is_symlink()):
            if shared:
                target.unlink()      # a computation that did not finish wrote into the file it shares
            continue
        kept[query.name] = "result/gene_expression/" + query.name + "/query.h5ad"
        for pattern in RECORD:
            for record in query.glob(pattern):
                saved = target.parent / ".query" / record.name
                if record.is_file() and not record.is_symlink() and not same_file(record, saved):
                    keep(record, saved)
        if shared or (target.is_file() and (target.stat().st_size, target.stat().st_mtime_ns)
                      == (source.stat().st_size, source.stat().st_mtime_ns)):
            continue
        keep(source, target)
asked = result.get("query_id")
if isinstance(asked, str) and asked in kept:
    result["query_file"] = kept[asked]
    result["query_file_note"] = ("query_file is in the run's result/ folder where the query ran, not in "
                                 "artifacts/: it is copied to the run's folder on the server when the "
                                 "run ends. Not finding it among the artifacts is expected.")
if isinstance(asked, str) and asked in linked:
    result["from_run"] = linked[asked]
# Save the complete response as evidence before bounding the transport envelope.
result.pop("markdown", None)
dest.mkdir(parents=True, exist_ok=True)
full = dest / "mcp_result.json"
full.write_text(json.dumps(result))
if "rows" in result:
    result["full_table"] = result["table"]
    result["rows_omitted"] = 0
    rows = result["rows"]
    result["rows"] = []
    size = len(json.dumps(result))
    for row in rows:
        size += len(json.dumps(row)) + 2
        if size > 12000:
            break
        result["rows"].append(row)
    result["rows_omitted"] = len(rows) - len(result["rows"])
    if result["rows_omitted"]:
        # How to reach the rest without code (model-written code is off by default, issue 150).
        result["rows_note"] = (f"{result['rows_omitted']} rows are not shown. get_summary with gene set to one "
                               "gene ranks that gene alone; read_text reads full_table a page at a time.")
if len(json.dumps(result)) > 14000:
    result = {k: result[k] for k in ("state", "query_id", "query_file", "query_file_note", "from_run")
              if k in result and len(json.dumps(result[k])) < 1000}
    result.update(response_omitted=True, full_result="gene_expression/mcp_result.json")
atlas = Path(os.environ["ATLAS_H5AD"])
stat = atlas.stat()
print(json.dumps({"result": result, "atlas": {"path": str(atlas.resolve()),
    "version": os.environ["AISCI_ATLAS_RELEASE"],
    "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}}, separators=(",", ":")))
'''

# A run that continues an earlier run of its chat reaches that run's atlas queries by their query_id
# (RCHENLAB/AiScientist#152): the server looks a query up only in its own data folder, which is the
# run's skill folder on HPC3, so before a call that names a query this run does not have, the gateway
# hard-links the earlier run's query into it (``LINK_EARLIER``: no copy of the counts, and only
# metadata on the login node). Runs inside the image before such a call: the server writes some of a
# query's files in place (gene_resolution.tsv on every submit_query), so each linked file but the
# counts first gets a copy of its own; and when submit_query may compute a linked query again (rerun,
# or a query that did not finish), the linked folder is removed, so the computation writes new files,
# never into the ones the earlier run keeps. A later call that names it links it again.
OWN_FILES = '''import json, os, shutil
from pathlib import Path
root = Path(os.environ["AISCI_DATA_DIR"]) / "atlas-expression-exploration"
submit = os.environ.get("AISCI_ATLAS_SUBMIT", "")
for mark in sorted(root.glob("*/.linked-from-*")):
    query = mark.parent
    if query.is_symlink() or not query.is_dir():
        continue
    try:
        done = json.loads((query / "done.json").read_text()).get("state")
    except (OSError, ValueError, AttributeError):
        done = None
    if submit == "rerun" or (submit and done != "COMPLETED"):
        shutil.rmtree(query)
        continue
    for path in sorted(query.iterdir()):
        if (path.name != "query.h5ad" and path.is_file() and not path.is_symlink()
                and path.stat().st_nlink > 1):
            own = path.with_name("." + path.name + ".own")
            shutil.copy2(path, own)
            os.replace(own, path)
'''

SERVER = "atlas-expression-exploration"
# A query folder's name, by the server's own rule (aiscientist_mcp.common.paths.safe_id).
_QUERY_ID = re.compile(r"[A-Za-z0-9._-]{1,120}")
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# What the server reads of a finished query: its record, its state, the counts and the tables.
_QUERY_FILES = ("summary_*.tsv", "gene_resolution.tsv", "done.json", "query.h5ad")


def query_folder(work_dir: str, query_id: str) -> str:
    """Where the server keeps ``query_id`` in a run whose work folder on HPC3 is ``work_dir``:
    ``$AISCI_DATA_DIR/atlas-expression-exploration/<query_id>``, with ``AISCI_DATA_DIR`` the skill's
    folder of the run (mcp_bridge sets it to ``$AISCIENTIST_ENV_DIR``)."""
    from .research_lab.tooling import skill_workdir
    return posixpath.join(work_dir, skill_workdir(SKILL), SERVER, query_id)


def link_earlier_script(dest: str, sources: "list[tuple[str, str]]") -> str:
    """The login-node command that links the first finished query of ``sources`` (``(run_id, its
    query folder)``, newest first) into ``dest``, unless ``dest`` holds the query already. Prints
    ``here``, ``linked <run_id>`` or ``missing``. ``state.json`` is linked last, so a folder that was
    not completed is not a query to the server, and is completed by the next call. Only test, mkdir,
    ln and touch: nothing is read or copied."""
    q = shlex.quote
    lines = [f"d={q(dest)}", 'if [ -e "$d/state.json" ]; then echo here; exit 0; fi']
    for run_id, src in sources:
        files = " ".join(f'"$s"/{name}' for name in _QUERY_FILES)
        lines += [
            f"s={q(src)}",
            'if [ -d "$s" ] && [ ! -L "$s" ] && [ -f "$s/state.json" ] && [ ! -L "$s/state.json" ] '
            '&& [ -f "$s/done.json" ] && [ -f "$s/query.h5ad" ] && [ ! -L "$s/query.h5ad" ]; then',
            '  mkdir -p "$d" || exit 1',
            f"  for f in {files}; do",
            '    if [ -f "$f" ] && [ ! -L "$f" ]; then ln -f "$f" "$d/" || exit 1; fi',
            "  done",
            f'  touch "$d/.linked-from-{run_id}" && ln -f "$s/state.json" "$d/state.json" || exit 1',
            f"  echo linked {run_id}",
            "  exit 0",
            "fi",
        ]
    lines.append("echo missing")
    return "\n".join(lines) + "\n"


def link_earlier_query(query_id: str, executor: Any) -> str:
    """Make ``query_id`` reachable in this run when an earlier run of the chat that this run continues
    computed it (``executor.continued_runs``: ``(run_id, work folder on HPC3)``, newest first, set by
    the gateway): linked on HPC3 while that run's folder is there, else copied from its results on the
    server (:func:`restore_earlier_query`). Returns the run it came from, or "" when nothing was done
    (this run has it, nothing to continue, no HPC3 session); raises ValueError when no such run has
    it any more, so the model reads what to do instead of the server's "unknown query_id"."""
    continued = tuple(getattr(executor, "continued_runs", None) or ())
    remote = getattr(executor, "remote", None)
    work = str(getattr(executor, "work_dir", "") or "")
    if (not continued or remote is None or not work.startswith("/")
            or not _QUERY_ID.fullmatch(query_id or "") or ".." in query_id):
        return ""
    sources = [(run_id, query_folder(folder, query_id)) for run_id, folder in continued
               if _RUN_ID.fullmatch(str(run_id)) and str(folder).startswith("/")
               and ".." not in str(folder).split("/")
               and posixpath.normpath(str(folder)) != posixpath.normpath(work)]
    if not sources:
        return ""
    try:
        done = remote.exec(link_earlier_script(query_folder(work, query_id), sources), timeout=60)
    except Exception:  # noqa: BLE001 - unreachable: the server answers for the query itself
        return ""
    said = (getattr(done, "stdout", "") or "").split()
    if not getattr(done, "ok", False) or not said:
        return ""
    if said[0] == "missing":
        restored = restore_earlier_query(query_id, executor, query_folder(work, query_id))
        if restored:
            return restored
        runs = ", ".join(run_id for run_id, _ in sources)
        raise ValueError(f"query_id {query_id!r} is neither in this run nor in the results of the "
                         f"earlier runs this chat continues ({runs}). Call submit_query with its genes "
                         "to compute it again.")
    return said[1] if said[0] == "linked" and len(said) > 1 else ""


def server_query_folder(run_dir: "str | Path", query_id: str) -> Path:
    """Where a run's query is on the server once the run's results came home: the run's ``result/``
    as the collector kept it on HPC3, ``gene_expression/<query_id>/query.h5ad`` with the server's
    record of it in ``.query/``."""
    return Path(run_dir) / "result" / "gene_expression" / query_id


def restore_earlier_query(query_id: str, executor: Any, dest: str) -> str:
    """Copy ``query_id`` into this run's query folder ``dest`` on HPC3 from the server, where the
    newest run this run continues that has it finished keeps it (``executor.continued_results``:
    ``(run_id, its folder on the server)``, newest first, set by the gateway). A run's folder on HPC3
    is removed when the run ends, after its results came home; the server answers a later message of
    the chat from that copy. Over SFTP (``put_file``: the data transfer host, not the login node),
    ``state.json`` last, so a copy that stopped half way is not a query to the server, and is made
    again by the next call. Marked ``.linked-from-<run>`` like a linked query: the counts are that
    run's result, not this one's. Returns the run, or "" when no server copy is complete."""
    remote = getattr(executor, "remote", None)
    if remote is None or not callable(getattr(remote, "put_file", None)):
        return ""
    q = shlex.quote
    for run_id, run_dir in tuple(getattr(executor, "continued_results", None) or ()):
        if not _RUN_ID.fullmatch(str(run_id)):
            continue
        folder = server_query_folder(run_dir, query_id)
        saved, counts, record = folder / ".query", folder / "query.h5ad", folder / ".query" / "state.json"
        try:
            state = json.loads((saved / "done.json").read_text(encoding="utf-8")).get("state")
        except (OSError, ValueError, AttributeError):
            continue
        if (state != "COMPLETED" or not record.is_file() or record.is_symlink()
                or not counts.is_file() or counts.is_symlink()):
            continue
        files = [p for pattern in _QUERY_FILES if pattern != "query.h5ad" for p in sorted(saved.glob(pattern))
                 if p.is_file() and not p.is_symlink()] + [counts]
        try:
            for path in files:
                remote.put_file(str(path), f"{dest}/{path.name}")
            remote.exec(f"touch {q(dest)}/.linked-from-{run_id}", timeout=60)
            remote.put_file(str(record), f"{dest}/state.json")
        except Exception:  # noqa: BLE001 - the next run that has it, else the model is told to compute it
            continue
        return str(run_id)
    return ""


def configured_atlases() -> dict[str, str]:
    """Normalized absolute atlas paths and pinned labels from deployment configuration."""
    configured = {}
    for entry in os.environ.get("AISCIENTIST_ATLAS_FILES", "").split(";"):
        label, sep, path = entry.strip().partition("=")
        if sep and label and path.startswith("/") and label.lower().split("/")[-1] != "latest":
            configured[posixpath.normpath(path)] = label
    return configured


def atlases_available() -> bool:
    """An atlas is listed in AISCIENTIST_ATLAS_FILES, or the shared-datasets store is on (a shared
    dataset's file can be attached as the primary atlas without being listed)."""
    return bool(configured_atlases() or os.environ.get("AISCIENTIST_SHARED_DATASETS_ROOT", "").strip())


def shared_release(path: str) -> "str | None":
    """``<slug>/<label>`` when ``path`` is a file the shared-datasets store lists, on the gateway host
    (``AISCIENTIST_SHARED_DATASETS_ROOT``) or in its verified HPC3 copy
    (``AISCIENTIST_HPC_SHARED_ROOT``/datasets): a shared atlas needs no AISCIENTIST_ATLAS_FILES entry.
    The version is checked against the store's records, so a look-alike path is refused."""
    path = posixpath.normpath(path or "")
    for env, sub in (("AISCIENTIST_SHARED_DATASETS_ROOT", ""), ("AISCIENTIST_HPC_SHARED_ROOT", "datasets")):
        base = os.environ.get(env, "").rstrip("/")
        base = posixpath.join(base, sub) if base and sub else base
        if not base or not path.startswith(base + "/"):
            continue
        parts = path[len(base) + 1:].split("/", 2)
        if len(parts) != 3 or not all(parts):
            continue
        slug, label, name = parts
        try:
            from ..gateway import shared_datasets as sd
            found = sd.resolve(slug, label, allow_withdrawn=True)
        except Exception:  # noqa: BLE001 - not a shared file: fall through to the configured list
            continue
        if any(f["name"] == name for f in found["files"]):
            return f"{slug}/{found['label']}"
    return None


def direct_call_refusal() -> str:
    """Keep raw shell access closed, including deployments with no usable atlas."""
    if atlases_available():
        from .mcp_bridge import protected_skill_tools
        return "Use the atlas bridge tools: " + ", ".join(protected_skill_tools(SKILL))
    return ("Atlas expression is not set up on this deployment: no atlas is listed in "
            "AISCIENTIST_ATLAS_FILES and there are no shared datasets.")


class AtlasAdapter:
    """Atlas-specific bindings and outputs; transport and tool schemas live in mcp_bridge."""

    def __init__(self, *, planner_name: Callable[[str], str]):
        flow = " -> ".join(planner_name(name) for name in
                           ("resolve_genes", "submit_query", "query_status", "get_summary"))
        plots = ", ".join(planner_name(name) for name in ("plot_dotplot", "plot_violin", "plot_featureplot"))
        self.description = (
            f" Flow: {flow}, {plots} -> {planner_name('write_report')}. "
            "Use these typed tools; run_in_environment refuses this skill. "
            "Uses the attached atlas read in place; outputs appear in gene_expression/. "
            "The outer Slurm job owns scheduling; submit_query uses inline and returns when complete.")

    def prepare(self, args: dict, executor: Any, *, tool: str = "") -> PreparedCall:
        atlas = str(getattr(executor, "dataset_path", "") or "")
        source = str(getattr(executor, "dataset_source", "") or "")
        configured = configured_atlases()
        version = configured.get(posixpath.normpath(atlas)) if atlas else None
        if not version and atlas and source:
            version = configured.get(posixpath.normpath(source))
        else:
            source = ""
        if not version and atlas:
            # A shared dataset's file (issue 100), on this host or its HPC3 copy.
            version = shared_release(atlas) or (shared_release(str(getattr(executor, "dataset_source", "") or "")))
        if not atlas.endswith(".h5ad") or not version:
            raise ValueError("Attach a primary .h5ad dataset listed in AISCIENTIST_ATLAS_FILES")
        paths = {posixpath.normpath(p) for p in (atlas, source) if p}
        names = {posixpath.basename(p) for p in paths}
        if args.get("atlas") and posixpath.normpath(args["atlas"]) not in paths and args["atlas"] not in names:
            raise ValueError("atlas must be the attached primary dataset")
        setup = ('export ATLAS_H5AD="$AISCIENTIST_DATASET"\n'
                 f"export AISCI_ATLAS_RELEASE={shlex.quote(version)}\n"
                 'ATLAS_OBS_COLS="$(python - <<\'AISCI_ATLAS_OBS\'\n' + OBS_COLUMNS +
                 'AISCI_ATLAS_OBS\n)" || exit $?\nexport ATLAS_OBS_COLS\n' +
                 'if [ -n "${AISCIENTIST_TOOL_CACHE:-}" ]; then\n'
                 '  export ATLAS_HGNC="$AISCIENTIST_TOOL_CACHE/atlas-expression/hgnc_complete_set.txt"\n'
                 'fi\n')
        if getattr(executor, "continued_runs", None):
            # A query an earlier run of this chat computed: linked in before the call, the files it
            # shares made this run's own inside the job (OWN_FILES).
            if isinstance(args.get("query_id"), str):
                link_earlier_query(args["query_id"], executor)
            submit = ("rerun" if args.get("rerun") else "submit") if tool == "submit_query" else ""
            setup += (f"export AISCI_ATLAS_SUBMIT={submit}\n"
                      "python - <<'AISCI_ATLAS_OWN' || exit $?\n" + OWN_FILES + "AISCI_ATLAS_OWN\n")
        # Both the source path and its session copy are accepted above. Let the
        # server read its bound copy through ATLAS_H5AD, never the source host path.
        arguments = {key: value for key, value in args.items() if key != "atlas"}
        return PreparedCall(arguments, setup, COLLECT, tool_cache=True, context={"copied_from": source})

    def finish(self, out: dict, payload: dict, ctx: Any, prepared: PreparedCall) -> dict:
        from . import run_manifest
        result, provenance = payload["result"], payload["atlas"]
        if not isinstance(provenance, dict):
            raise ValueError("Invalid atlas provenance")
        source = prepared.context.get("copied_from")
        recorded = {**provenance, "copied_from": source} if source else provenance
        run_manifest.update(ctx, lambda doc: doc.update(atlas=recorded))
        # Preserve the old flat Atlas API without allowing tool data to replace
        # trusted execution status, artifacts or image provenance.
        reserved = {"status", "error", "stdout", "stderr", "returncode", "artifacts", "provenance",
                    "environment", "execution_mode", "skill", "mcp", "atlas"}
        response = {**{k: v for k, v in result.items() if k not in reserved},
                    **{k: v for k, v in out.items() if k != "stdout"}, "atlas": provenance}
        if result.get("state") in {"FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY"}:
            response.update(status="error", error=f"Atlas query ended in {result['state']}")
        return response
