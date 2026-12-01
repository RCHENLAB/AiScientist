"""An atlas query's per-cell counts are a result of the run, and a run that continues an earlier run
of its chat reaches that run's queries (RCHENLAB/AiScientist#152, item 5).

The server (atlas-expression-exploration) writes ``query.h5ad`` with ``state.json`` into the run's
skill folder on HPC3 and finds a query only there. Pinned down here: the collector keeps a finished
query's counts in the run's ``result/`` (never ``artifacts/``), linked when it can; the report folder
files them under ``results/datasets/``; the gateway hard-links an earlier run's finished query into the
new run by its query_id, with nothing read or copied on the login node; inside the job a linked query's
files become the run's own before the server can write into them, and a computation never writes into
the counts the earlier run keeps. The login-node command runs here under bash on real folders."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiscientist.agents import atlas_expression as atlas
from aiscientist.gateway.executor import ExecResult

QID = "Lens_scRNA_allcells__CRYAA_CRYAB"


def _query(folder: Path, state: str | None = "COMPLETED", counts: bytes = b"H5AD counts") -> Path:
    """A query folder as the server leaves it."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps({"query_id": folder.name, "state": "RUNNING"}))
    if state is not None:
        (folder / "done.json").write_text(json.dumps({"state": state}))
    (folder / "query.h5ad").write_bytes(counts)
    (folder / "gene_resolution.tsv").write_text("query\tatlas_gene\nCRYAA\tCRYAA\n")
    (folder / "summary_majorclass.tsv").write_text("majorclass\tgene\nLens\tCRYAA\n")
    (folder / "dotplot_majorclass.png").write_bytes(b"\x89PNG dot")
    return folder


def _collect(tmp_path: Path, monkeypatch, capsys, run: Path, answer: dict, work: Path | None = None) -> dict:
    """The image's collector after one call of a run whose folders are ``run/{work,artifacts,result}``."""
    data = run / "work" / "env" / atlas.SKILL
    raw, source = tmp_path / "answer.json", tmp_path / "atlas.h5ad"
    raw.write_text(json.dumps(answer))
    source.write_text("atlas; never parsed")
    for key, value in {"AISCI_DATA_DIR": data, "AISCIENTIST_ARTIFACTS": run / "artifacts",
                       "AISCIENTIST_WORK": work or run / "work", "ATLAS_H5AD": source,
                       "AISCI_MCP_RESULT": raw, "AISCI_ATLAS_RELEASE": "heca/v2026.11.1"}.items():
        monkeypatch.setenv(key, str(value))
    exec(atlas.COLLECT, {})
    return json.loads(capsys.readouterr().out)["result"]


def _run(root: Path, name: str = "run") -> Path:
    run = root / name
    for sub in ("work", "artifacts", "result"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    return run


def _data(run: Path) -> Path:
    return run / "work" / "env" / atlas.SKILL / atlas.SERVER


# --- the counts are kept with the run's results ---------------------------------------------------

def test_a_finished_querys_counts_go_to_the_runs_result_folder_not_its_artifacts(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    query = _query(_data(run) / QID)
    shown = _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID, "state": "COMPLETED"})
    kept = run / "result" / "gene_expression" / QID / "query.h5ad"
    assert kept.read_bytes() == b"H5AD counts"
    assert os.path.samefile(kept, query / "query.h5ad")            # linked: the counts are not copied
    assert shown["query_file"] == f"result/gene_expression/{QID}/query.h5ad"
    # The model is told it will not find the file among the artifacts (prod run 27915b26836c called a
    # missing query.h5ad a data-integrity problem in its reply).
    assert "not in artifacts/" in shown["query_file_note"] and "when the run ends" in shown["query_file_note"]
    assert not list((run / "artifacts").rglob("*.h5ad"))            # artifacts/ is copied after every call
    assert (run / "artifacts" / "gene_expression" / QID / "summary_majorclass.tsv").is_file()
    assert not list((run / "result").rglob(".*.part"))              # no half-written file left behind
    # with the counts, what the server needs to find the query again once the run's HPC3 folder is gone
    for name in ("state.json", "done.json", "gene_resolution.tsv", "summary_majorclass.tsv"):
        assert os.path.samefile(kept.parent / ".query" / name, query / name), name
    assert sorted(p.name for p in kept.parent.iterdir()) == [".query", "query.h5ad"]   # its figures are in artifacts/
    # the next call of the run finds it kept and leaves it as it is
    before = kept.stat().st_ino
    _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID, "state": "COMPLETED"})
    assert kept.stat().st_ino == before


def test_where_no_link_can_be_made_the_counts_are_copied(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    _query(_data(run) / QID)

    def refuse(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", refuse)
    _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID})
    kept = run / "result" / "gene_expression" / QID / "query.h5ad"
    assert kept.read_bytes() == b"H5AD counts" and kept.stat().st_nlink == 1


def test_an_unfinished_query_is_not_kept_and_a_copy_it_wrote_into_is_dropped(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    query = _query(_data(run) / QID, state=None)                 # still running, or the job was killed
    shown = _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID, "state": "RUNNING"})
    assert not (run / "result" / "gene_expression").exists() and "query_file" not in shown
    # A finished query is kept; then a rerun fails while it writes the counts the kept copy shares.
    (query / "done.json").write_text('{"state": "COMPLETED"}')
    _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID})
    kept = run / "result" / "gene_expression" / QID / "query.h5ad"
    assert kept.is_file()
    (query / "done.json").write_text('{"state": "FAILED"}')
    _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID, "state": "FAILED"})
    assert not kept.exists()


def test_a_query_linked_from_an_earlier_run_stays_that_runs_result(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    query = _query(_data(run) / QID)
    (query / ".linked-from-1843e2dfdfe0").touch()
    shown = _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID, "state": "COMPLETED"})
    assert not (run / "result" / "gene_expression").exists()
    assert shown["from_run"] == "1843e2dfdfe0" and "query_file" not in shown
    # the tables the run read from it are with its results, as for a query of its own
    assert (run / "artifacts" / "gene_expression" / QID / "summary_majorclass.tsv").is_file()


def test_without_the_runs_result_folder_beside_its_work_the_counts_stay_where_they_are(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    _query(_data(run) / QID)
    shown = _collect(tmp_path, monkeypatch, capsys, run, {"query_id": QID}, work=tmp_path / "shared-work")
    assert not (run / "result" / "gene_expression").exists() and "query_file" not in shown
    assert (run / "artifacts" / "gene_expression" / QID / "gene_resolution.tsv").is_file()


def test_the_report_folder_files_the_counts_under_datasets(tmp_path):
    from aiscientist.reporting import report_folder as R
    run = tmp_path / "1843e2dfdfe0"
    for rel, content in {f"result/gene_expression/{QID}/query.h5ad": b"H5AD counts",
                         f"result/gene_expression/{QID}/.query/state.json": b'{"cmd": ["/dfs3b/x"]}',
                         f"result/gene_expression/{QID}/.query/summary_majorclass.tsv": b"majorclass\tgene\n",
                         f"artifacts/extra/gene_expression/{QID}/summary_majorclass.tsv": b"majorclass\tgene\n",
                         "artifacts/report/plan.yaml": b"plan: 1\nsteps: []\n"}.items():
        (run / rel).parent.mkdir(parents=True, exist_ok=True)
        (run / rel).write_bytes(content)
    dest = tmp_path / "download"
    assert R.build_report_folder(run, dest) == []
    assert (dest / "results" / "datasets" / "gene_expression" / QID / "query.h5ad").read_bytes() == b"H5AD counts"
    # the server's record of the query (HPC3 paths, a second copy of the tables) is not in the download
    assert not [p for p in dest.rglob("*") if ".query" in p.parts or p.name == "state.json"]


# --- a run that continues an earlier run reaches its queries ----------------------------------------

class _Login:
    """HPC3's login node over this machine's folders: each command runs under bash."""

    def __init__(self):
        self.commands: list[str] = []

    def exec(self, command, timeout=60.0):
        self.commands.append(command)
        done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=timeout)
        return ExecResult(command, done.returncode, done.stdout, done.stderr)

    def put_file(self, local_path, remote_path):
        """SFTP to the data transfer host: the parent made, the file written."""
        self.commands.append(f"put {Path(remote_path).name}")
        Path(remote_path).parent.mkdir(parents=True, exist_ok=True)
        Path(remote_path).write_bytes(Path(local_path).read_bytes())


def _executor(run: Path, continued) -> SimpleNamespace:
    return SimpleNamespace(remote=_Login(), work_dir=str(run / "work"), continued_runs=tuple(continued))


def test_a_query_of_the_run_this_one_continues_is_linked_in_by_its_query_id(tmp_path):
    earlier, follow = _run(tmp_path, "1843e2dfdfe0"), _run(tmp_path, "3a210fe6bc81")
    source = _query(_data(earlier) / QID)
    ex = _executor(follow, [("1843e2dfdfe0", str(earlier / "work"))])
    assert atlas.link_earlier_query(QID, ex) == "1843e2dfdfe0"
    here = _data(follow) / QID
    for name in ("state.json", "done.json", "query.h5ad", "gene_resolution.tsv", "summary_majorclass.tsv"):
        assert os.path.samefile(here / name, source / name), name
    assert (here / ".linked-from-1843e2dfdfe0").is_file()
    assert not (here / "dotplot_majorclass.png").exists()      # its figures stay the earlier run's
    # the login node only tests, makes folders and links: nothing is read or copied there
    command = ex.remote.commands[0]
    for word in ("cat ", "cp ", "rsync", "head ", "python"):
        assert word not in command
    # it is there now: the next call that names it changes nothing
    assert atlas.link_earlier_query(QID, ex) == ""
    assert (here / "query.h5ad").stat().st_ino == (source / "query.h5ad").stat().st_ino


def test_the_newest_run_that_has_the_query_is_the_one_linked(tmp_path):
    first, second, follow = (_run(tmp_path, n) for n in ("aaaa", "bbbb", "cccc"))
    _query(_data(first) / QID, counts=b"first")
    _query(_data(second) / QID, counts=b"second")
    ex = _executor(follow, [("bbbb", str(second / "work")), ("aaaa", str(first / "work"))])
    assert atlas.link_earlier_query(QID, ex) == "bbbb"
    assert (_data(follow) / QID / "query.h5ad").read_bytes() == b"second"


@pytest.mark.parametrize("earlier_state", ["absent", "unfinished"])
def test_a_query_no_continued_run_has_finished_says_to_submit_it_again(tmp_path, earlier_state):
    earlier, follow = _run(tmp_path, "1843e2dfdfe0"), _run(tmp_path, "3a210fe6bc81")
    if earlier_state == "unfinished":
        _query(_data(earlier) / QID, state=None)
    ex = _executor(follow, [("1843e2dfdfe0", str(earlier / "work"))])
    with pytest.raises(ValueError, match="submit_query"):
        atlas.link_earlier_query(QID, ex)
    assert not (_data(follow) / QID / "state.json").exists()


def test_a_run_that_continues_nothing_or_a_bad_query_id_asks_nothing_of_hpc3(tmp_path):
    follow = _run(tmp_path, "3a210fe6bc81")
    for continued, query_id in (([], QID), ([("aaaa", "/dfs/aaaa/work")], "../../etc"),
                                ([("aaaa", "/dfs/aaaa/work")], "a/b"), ([("../x", "/dfs/x/work")], QID)):
        ex = _executor(follow, continued)
        assert atlas.link_earlier_query(query_id, ex) == ""
        assert ex.remote.commands == []
    # the run's own query is not looked for in itself
    ex = _executor(follow, [("3a210fe6bc81", str(follow / "work"))])
    assert atlas.link_earlier_query(QID, ex) == "" and ex.remote.commands == []


def _server_copy(server: Path, run_id: str, *, state: str | None = "COMPLETED", counts: bytes = b"H5AD counts",
                 without: tuple[str, ...] = ()) -> Path:
    """A run's results on the server once they came home: ``<run>/result/gene_expression/<query>/``."""
    folder = server / run_id / "result" / "gene_expression" / QID
    _query(folder / ".query", state=state, counts=counts)
    (folder / ".query" / "dotplot_majorclass.png").unlink()
    (folder / ".query" / "query.h5ad").rename(folder / "query.h5ad")
    for name in without:
        (folder / name if name == "query.h5ad" else folder / ".query" / name).unlink()
    return folder


def _ended(tmp_path, *, results) -> tuple[Path, SimpleNamespace]:
    """A follow-up whose earlier run ended: its folder on HPC3 is gone, its results are on the server."""
    earlier, follow = _run(tmp_path, "1843e2dfdfe0"), _run(tmp_path, "3a210fe6bc81")
    ex = _executor(follow, [("1843e2dfdfe0", str(earlier / "work"))])
    ex.continued_results = tuple(results)
    return follow, ex


def test_a_query_of_a_run_that_ended_comes_back_from_the_server(tmp_path):
    server = tmp_path / "server"
    copy = _server_copy(server, "1843e2dfdfe0")
    follow, ex = _ended(tmp_path, results=[("1843e2dfdfe0", str(server / "1843e2dfdfe0"))])
    assert atlas.link_earlier_query(QID, ex) == "1843e2dfdfe0"
    here = _data(follow) / QID
    for name in ("state.json", "done.json", "gene_resolution.tsv", "summary_majorclass.tsv"):
        assert (here / name).read_bytes() == (copy / ".query" / name).read_bytes(), name
    assert (here / "query.h5ad").read_bytes() == (copy / "query.h5ad").read_bytes()
    assert (here / ".linked-from-1843e2dfdfe0").is_file()           # the earlier run's result, not this run's
    # copied over SFTP, state.json last: a copy that stopped half way is not a query to the server
    puts = [c for c in ex.remote.commands if c.startswith("put ")]
    assert puts[-1] == "put state.json" and "put query.h5ad" in puts
    assert not any("cp " in c or "rsync" in c for c in ex.remote.commands)
    # it is there now: the next call that names it changes nothing
    ex.remote.commands.clear()
    assert atlas.link_earlier_query(QID, ex) == "" and not any(c.startswith("put ") for c in ex.remote.commands)


def test_the_newest_ended_run_with_a_finished_copy_is_the_one_used(tmp_path):
    server = tmp_path / "server"
    _server_copy(server, "bbbb", without=("query.h5ad",))             # its counts were not kept
    _server_copy(server, "aaaa", counts=b"older")
    follow, ex = _ended(tmp_path, results=[("bbbb", str(server / "bbbb")), ("aaaa", str(server / "aaaa"))])
    assert atlas.link_earlier_query(QID, ex) == "aaaa"
    assert (_data(follow) / QID / "query.h5ad").read_bytes() == b"older"


@pytest.mark.parametrize("copy", ["none", "unfinished", "no record", "upload fails"])
def test_without_a_complete_server_copy_the_model_is_told_to_compute_it_again(tmp_path, copy):
    server = tmp_path / "server"
    if copy == "unfinished":
        _server_copy(server, "1843e2dfdfe0", state="FAILED")
    elif copy in ("no record", "upload fails"):
        _server_copy(server, "1843e2dfdfe0", without=("state.json",) if copy == "no record" else ())
    follow, ex = _ended(tmp_path, results=[("1843e2dfdfe0", str(server / "1843e2dfdfe0"))])
    if copy == "upload fails":
        def refuse(*_a):
            raise OSError("transfer host unreachable")
        ex.remote.put_file = refuse
    with pytest.raises(ValueError, match="submit_query"):
        atlas.link_earlier_query(QID, ex)
    assert not (_data(follow) / QID / "state.json").exists()


def _own_files(monkeypatch, run: Path, submit: str) -> None:
    monkeypatch.setenv("AISCI_DATA_DIR", str(run / "work" / "env" / atlas.SKILL))
    monkeypatch.setenv("AISCI_ATLAS_SUBMIT", submit)
    exec(atlas.OWN_FILES, {})


def _linked(tmp_path, state: str = "COMPLETED") -> tuple[Path, Path]:
    earlier, follow = _run(tmp_path, "1843e2dfdfe0"), _run(tmp_path, "3a210fe6bc81")
    source = _query(_data(earlier) / QID, state=state)
    ex = _executor(follow, [("1843e2dfdfe0", str(earlier / "work"))])
    assert atlas.link_earlier_query(QID, ex) == "1843e2dfdfe0"
    return source, _data(follow) / QID


def test_inside_the_job_a_linked_querys_files_become_the_runs_own_but_its_counts(tmp_path, monkeypatch):
    source, here = _linked(tmp_path)
    _own_files(monkeypatch, here.parents[4], "")
    for name in ("state.json", "done.json", "gene_resolution.tsv", "summary_majorclass.tsv"):
        assert not os.path.samefile(here / name, source / name), name
        assert (here / name).read_bytes() == (source / name).read_bytes()
    assert os.path.samefile(here / "query.h5ad", source / "query.h5ad")
    # what the server writes in place (gene_resolution.tsv on every submit_query) is now its own
    (here / "gene_resolution.tsv").write_text("rewritten")
    assert (source / "gene_resolution.tsv").read_text().startswith("query\t")
    assert not list(here.glob(".*.own"))


@pytest.mark.parametrize("submit,state,kept", [
    ("", "COMPLETED", True), ("submit", "COMPLETED", True),
    ("submit", "FAILED", False), ("rerun", "COMPLETED", False),
])
def test_a_computation_never_writes_into_the_counts_an_earlier_run_keeps(tmp_path, monkeypatch, submit, state, kept):
    source, here = _linked(tmp_path, state=state)
    _own_files(monkeypatch, here.parents[4], submit)
    assert here.exists() is kept
    assert (source / "query.h5ad").read_bytes() == b"H5AD counts"     # the earlier run's are untouched
    assert sorted(p.name for p in source.iterdir()) == sorted(
        ["state.json", "done.json", "query.h5ad", "gene_resolution.tsv", "summary_majorclass.tsv",
         "dotplot_majorclass.png"])


def test_the_adapter_links_before_the_call_and_owns_the_files_in_the_job(tmp_path, monkeypatch):
    earlier, follow = _run(tmp_path, "1843e2dfdfe0"), _run(tmp_path, "3a210fe6bc81")
    _query(_data(earlier) / QID)
    dataset = "/shared/heca/v2026.11.1/Lens_scRNA_allcells.h5ad"
    monkeypatch.setenv("AISCIENTIST_ATLAS_FILES", "heca/v2026.11.1=" + dataset)
    adapter = atlas.AtlasAdapter(planner_name=lambda name: name)
    ex = _executor(follow, [("1843e2dfdfe0", str(earlier / "work"))])
    ex.dataset_path = dataset
    prepared = adapter.prepare({"query_id": QID, "groupby": "celltype"}, ex, tool="plot_violin")
    assert (_data(follow) / QID / "state.json").is_file()
    assert "export AISCI_ATLAS_SUBMIT=\n" in prepared.setup and atlas.OWN_FILES in prepared.setup
    rerun = adapter.prepare({"genes": "CRYAA,CRYAB", "rerun": True}, ex, tool="submit_query")
    assert "export AISCI_ATLAS_SUBMIT=rerun\n" in rerun.setup
    # a run that continues nothing runs exactly as before
    fresh = SimpleNamespace(dataset_path=dataset, remote=_Login(), work_dir=str(follow / "work"))
    plain = adapter.prepare({"query_id": QID}, fresh, tool="query_status")
    assert atlas.OWN_FILES not in plain.setup and fresh.remote.commands == []


# --- where the gateway finds the runs a run continues -----------------------------------------------

def test_the_gateway_names_the_continued_runs_work_folders_newest_first(tmp_path, monkeypatch):
    from aiscientist.gateway import app as gw
    from aiscientist.gateway import hpc_layout
    root = "/dfs3b/lab/aiscientist"
    monkeypatch.delenv("AISCIENTIST_HPC_WORK", raising=False)
    this = hpc_layout.session_run(root, "sess2", "bbbb")
    conn = SimpleNamespace(run_homes={"bbbb": this}, workspace=tmp_path, owner="alice",
                           executor=SimpleNamespace(username="alice"),
                           settings=SimpleNamespace(shared_root=root))
    # aaaa ran in an earlier session: its own record says where
    (tmp_path / "aaaa").mkdir()
    (tmp_path / "aaaa" / "hpc3_home.json").write_text(json.dumps(
        hpc_layout.session_run(root, "sess1", "aaaa").to_json()))
    # cccc's record names a folder that is not this user's: never used
    (tmp_path / "cccc").mkdir()
    (tmp_path / "cccc" / "hpc3_home.json").write_text(json.dumps(
        {"run_id": "cccc", "layout": "session", "root": "/tmp/elsewhere/cccc", "session_id": "x"}))
    prior = {"run_id": "bbbb", "session": [{"run_id": "cccc"}, {"run_id": "aaaa"}, {"run_id": "../x"}]}
    assert gw._continued_runs(conn, prior) == (
        ("bbbb", f"{root}/sessions/sess2/runs/bbbb/analysis/work"),
        ("aaaa", f"{root}/sessions/sess1/runs/aaaa/analysis/work"))
    assert gw._continued_runs(conn, None) == ()
    # and where each one's results are on the server, once its folder on HPC3 is removed
    assert gw._continued_results(conn, prior) == (("bbbb", str(tmp_path / "bbbb")), ("aaaa", str(tmp_path / "aaaa")))
    monkeypatch.setenv("AISCIENTIST_HPC_WORK", "/dfs3b/shared/work")
    assert gw._continued_runs(conn, prior) == ()
    assert gw._continued_results(conn, prior) == ()
