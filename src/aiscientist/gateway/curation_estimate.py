"""A RetiGene curation's model cost on the plan card, before anything is spent (RCHENLAB/AiScientist#179).

A curation (retigene-rag's ``submit_curation``) reads the corpus's dosage sentences with the session's model;
on the user's own priced key that is their money. The server prices a curation without a model call
(``estimate_only=true``), but the corpus sits on HPC3, so its estimate is one CPU job there. So:

- On the lab's shared model or the session's GPU there is no money to approve: no job, and the card says
  that the curation costs nothing on the user's API account.
- On a priced key the estimate is started as soon as the first draft of the plan names the curation, while
  the plan is still being reviewed (:func:`start_early`), and the card waits for it when it is shown, until
  ``AISCIENTIST_CURATION_ESTIMATE_WAIT_S`` (90 s) after it started (:func:`plan_costs`). An estimate still in the HPC3 queue then
  does not hold the card: the step shows "estimate not finished" and the cap that applies without one (what is
  left of the budget, at most $20). When it comes back it is added to the waiting card, and the cap is then
  set from it (:func:`follow_late`, :func:`fill_card`); approving the plan never waits for it.
- An estimate is the same for everyone with the same server, index, terms, model and prices, so it is kept a
  week (:class:`EstimateCache`, in the state directory): a later plan with the same curation shows it with no
  job at all.
- The card shows the estimate and the cap the plan is approved with: the estimate's upper end with headroom
  (``retigene.approved_cap``), or the cap the user set (``curation_cap.UserCaps``). A ``max_cost_usd`` the
  planner wrote into the step on its own is a guess and does not count. The cap is written into the curation
  step's settings, which the run applies whatever the model sends, so approving the plan
  approves that cost; the server does not start a curation whose estimate is above it, and the relay stops
  answering at it (``RetigeneAdapter.prepare``).
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..agents import retigene
from ..agents.plan_doc import PlanError, parse_plan_yaml, with_settings
from .curation_cap import SETTING, UserCaps, positive, restate

#: How long the plan card waits for an estimate that is still running (its HPC3 queue included).
DEFAULT_WAIT_S = 90.0
CACHE_FILE = "retigene_estimates.json"
CACHE_TTL_S = 7 * 86400
CACHE_MAX = 200
#: Estimates kept on a :class:`JobBoard` once they are back (a running one is never dropped).
BOARD_MAX = 64


def wait_seconds() -> float:
    try:
        value = float(os.environ.get("AISCIENTIST_CURATION_ESTIMATE_WAIT_S", "") or DEFAULT_WAIT_S)
    except ValueError:
        value = DEFAULT_WAIT_S
    return max(0.0, value)


def cache_key(args: dict, *, version: str, index: str, model: str, rates: Any) -> str:
    """What an estimate depends on: the server release, the index, the model and its prices, and the terms
    (in any order or case). Not the question: the server's estimate does not read it."""
    terms = sorted({" ".join(str(t).split()).lower() for t in args.get("terms") or [] if str(t).strip()})
    payload = json.dumps({"server": retigene.SERVER, "version": version, "index": index, "model": model,
                          "rates": [float(r) for r in (rates or (0, 0))], "terms": terms}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


class EstimateCache:
    """Server estimates by :func:`cache_key`, in memory and, when ``path`` is given, in that JSON file, so a
    restart keeps them. Only real estimates are kept (state ESTIMATE): never an error, and never a reused
    curation, which is one user's own."""

    def __init__(self, path: "Path | None" = None, *, ttl_s: float = CACHE_TTL_S,
                 clock: Callable[[], float] = time.time) -> None:
        self.path, self.ttl_s, self.clock = path, ttl_s, clock
        self._lock = threading.Lock()
        self._items: "dict[str, dict] | None" = None

    def _load(self) -> dict:
        if self._items is None:
            self._items = {}
            if self.path is not None:
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._items = {k: v for k, v in data.items() if isinstance(v, dict)} \
                        if isinstance(data, dict) else {}
                except (OSError, ValueError):
                    pass
        return self._items

    def get(self, key: str) -> "dict | None":
        with self._lock:
            item = self._load().get(key)
        if not item or self.clock() - float(item.get("at") or 0) > self.ttl_s:
            return None
        summary = item.get("summary")
        return dict(summary) if isinstance(summary, dict) and summary.get("state") == "ESTIMATE" else None

    def put(self, key: str, summary: dict) -> None:
        if summary.get("state") != "ESTIMATE":
            return
        kept = {k: v for k, v in summary.items() if k not in ("cached",)}
        with self._lock:
            items = self._load()
            items[key] = {"at": self.clock(), "summary": kept}
            if len(items) > CACHE_MAX:
                for old in sorted(items, key=lambda k: float(items[k].get("at") or 0))[:len(items) - CACHE_MAX]:
                    items.pop(old, None)
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp = tempfile.mkstemp(prefix=".retigene-estimates-", dir=self.path.parent)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(items, fh)
                    os.replace(tmp, self.path)
                except OSError as exc:  # a cache that cannot be written only costs a job next time
                    print(f"[curation-estimate] cache not written: {exc}")


_SHARED: "dict[str, EstimateCache]" = {}
_SHARED_LOCK = threading.Lock()


def shared_cache() -> EstimateCache:
    """The gateway's cache: in ``AISCIENTIST_STATE_DIR`` when that is set, else in memory only."""
    state = os.environ.get("AISCIENTIST_STATE_DIR", "").strip()
    with _SHARED_LOCK:
        if state not in _SHARED:
            _SHARED[state] = EstimateCache(Path(state) / CACHE_FILE if state else None)
        return _SHARED[state]


class JobBoard:
    """Estimates by key, running or back. The gateway has one (:func:`shared_board`), so a plan edited or
    answered while its curation's estimate is still in the HPC3 queue waits for that job, not a second one."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}


_BOARD = JobBoard()


def shared_board() -> JobBoard:
    return _BOARD


def _call_back(callback: Callable[[dict], None], summary: dict) -> None:
    try:
        callback(dict(summary))
    except Exception as exc:  # noqa: BLE001 - a late estimate never breaks anything else
        print(f"[curation-estimate] late estimate not delivered: {type(exc).__name__}: {exc}")


class Estimator:
    """One run's estimates. Each key is estimated once, by a thread that calls ``call(args)`` (the
    curation tool with ``estimate_only=true``: an HPC3 job) in the context of the code that started it
    (the run's), unless the cache has it already; an estimate that failed is tried again when it is
    asked for again. ``scope`` keeps one user's jobs apart from another's on a shared ``board``: a
    reused curation is that user's own."""

    def __init__(self, call: Callable[[dict], Any], cache: "EstimateCache | None" = None, *,
                 board: "JobBoard | None" = None, scope: str = "") -> None:
        self._call, self._cache = call, cache if cache is not None else EstimateCache()
        self._board = board if board is not None else JobBoard()
        self._scope = scope

    def _job(self, key: str) -> "dict | None":
        return self._board.jobs.get(f"{self._scope}:{key}")

    def start(self, args: dict, key: str) -> bool:
        """Start estimating ``args`` unless it is known or running. True when a job was started."""
        jobs = self._board.jobs
        with self._board.lock:
            job = self._job(key)
            if job is not None and (not job["done"].is_set()
                                    or job["summary"].get("state") in ("ESTIMATE", "REUSED")):
                return False
            cached = self._cache.get(key)
            job = {"done": threading.Event(), "summary": {}, "then": [], "at": time.monotonic()}
            if cached is not None:
                job["summary"] = {**cached, "cached": True}
                job["done"].set()
            jobs[f"{self._scope}:{key}"] = job
            if len(jobs) > BOARD_MAX:
                for old in [k for k, j in jobs.items() if j["done"].is_set() and j is not job][:len(jobs) - BOARD_MAX]:
                    jobs.pop(old, None)
        if cached is not None:
            return False
        context = contextvars.copy_context()
        threading.Thread(target=context.run, args=(self._run, args, key, job), daemon=True,
                         name="retigene-estimate").start()
        return True

    def _run(self, args: dict, key: str, job: dict) -> None:
        try:
            summary = retigene.estimate_summary(self._call(dict(args)))
        except Exception as exc:  # noqa: BLE001 - an estimate never fails a plan
            summary = {"state": "ERROR", "error": f"{type(exc).__name__}: {exc}"[:400]}
        if summary.get("state") == "ESTIMATE":
            self._cache.put(key, summary)
        with self._board.lock:
            job["summary"] = summary
            job["done"].set()
            then, job["then"] = job["then"], []
        for callback in then:
            _call_back(callback, summary)

    def ready(self, key: str) -> bool:
        job = self._job(key)
        return job is not None and job["done"].is_set()

    def on_done(self, key: str, callback: Callable[[dict], None]) -> None:
        """Call ``callback(summary)`` once the estimate of ``key`` is back: now, when it is."""
        with self._board.lock:
            job = self._job(key)
            if job is None:
                return
            if not job["done"].is_set():
                job["then"].append(callback)
                return
            summary = dict(job["summary"])
        _call_back(callback, summary)

    def result(self, args: dict, key: str, *, wait_s: float, should_stop: "Callable[[], bool] | None" = None,
               poll_s: float = 1.0) -> dict:
        """The estimate of ``args``, waiting for a running one until ``wait_s`` after it started (a plan
        edited while it runs adds no wait of its own): state PENDING when it has not come back by then
        (it goes on: :func:`follow_late`), STOPPED when the run is."""
        self.start(args, key)
        job = self._job(key)
        deadline = job["at"] + wait_s
        while not job["done"].is_set():
            if should_stop is not None and should_stop():
                return {"state": "STOPPED", "error": "the run was stopped before the estimate came back"}
            left = deadline - time.monotonic()
            if left <= 0:
                waited = f"{round(wait_s)} s" if wait_s < 120 else f"{round(wait_s / 60)} min"
                return {"state": "PENDING", "error": f"no answer from HPC3 after {waited}"}
            job["done"].wait(min(poll_s, left))
        return dict(job["summary"])


def _curation_steps(doc_yaml: str, tool: str) -> list:
    """``[(number, step)]`` of the plan's curations that spend: the steps running ``tool`` that are not an
    estimate alone. [] for a document that does not parse (the card shows it without a cost then)."""
    try:
        doc = parse_plan_yaml(doc_yaml)
    except PlanError:
        return []
    named = re.compile(r"(?<![\w])" + re.escape(tool) + r"(?![\w])")
    return [(n, s) for n, s in enumerate(doc.steps, 1)
            if (s.tool == tool or (not s.tool and named.search(s.text)))
            and s.settings.get("estimate_only") is not True]


def start_early(agenda: "list[str]", *, tool: str, question: str, binding: Callable[[], Any],
                estimator: Estimator, key_of: Callable[[dict, Any], str]) -> bool:
    """Start the estimate of a curation the first draft of a plan names (by its tool's name), so its HPC3
    job runs while the plan is reviewed. Nothing on an unpriced model. True when a job was started."""
    named = re.compile(r"(?<![\w])" + re.escape(tool) + r"(?![\w])")
    if not any(named.search(str(line)) and "estimate_only=true" not in str(line).replace(" ", "").lower()
               for line in agenda or []):
        return False
    try:
        b = binding()
    except Exception:  # noqa: BLE001 - the card says why when it is shown
        return False
    if not b.metered:
        return False
    args = retigene.estimate_arguments({}, question)
    return estimator.start(args, key_of(args, b))


def plan_costs(doc_yaml: str, *, tool: str, question: str, binding: Callable[[], Any],
               estimator: "Estimator | None", key_of: Callable[[dict, Any], str], wait_s: float,
               should_stop: "Callable[[], bool] | None" = None,
               on_wait: "Callable[[], None] | None" = None,
               ceiling_usd: "float | None" = None,
               user: "UserCaps | None" = None) -> "tuple[list[dict], str]":
    """``(what the card says of each curation the plan runs, the plan document with the caps it is approved
    with)``. ``binding()`` is the session's model as the curation reads with it (``mcp_model_relay.Binding``),
    or raises with the reason it cannot run; ``key_of(args, binding)`` the estimate's cache key;
    ``ceiling_usd`` the most one curation may spend whatever the budget (said with a cap that is the budget's);
    ``user`` what the user said and did about the cap. A curation whose estimate is not back after ``wait_s``
    (state PENDING) has the budget's cap and its ``estimate_key``, by which :func:`follow_late` adds the
    estimate to the card later.

    ``cap_source`` says where a cap comes from: "user", "estimate", "budget" (no estimate), or "plan" when
    there is nothing but the planner's own number to hold the curation to."""
    steps = _curation_steps(doc_yaml, tool)
    if not steps:
        return [], doc_yaml
    try:
        b = binding()
    except Exception as exc:  # noqa: BLE001 - a GatewayError's message is written for the user
        why = " ".join(str(getattr(exc, "message", "") or exc).split())[:400]
        return [{"step": n, "id": s.id, "state": "UNAVAILABLE", "error": why} for n, s in steps], doc_yaml
    if not b.metered:
        return [{"step": n, "id": s.id, "state": "FREE", "model": b.model, "metered": False}
                for n, s in steps], doc_yaml
    budget = positive(b.cap) if b.cap is not None else None
    jobs = []
    for n, s in steps:
        args = retigene.estimate_arguments(s.settings, question)
        key = key_of(args, b)
        if estimator is not None:
            estimator.start(args, key)
        jobs.append((n, s, args, key))
    if estimator is not None and on_wait is not None and not all(estimator.ready(k) for *_, k in jobs):
        on_wait()
    entries: list[dict] = []
    caps: "dict[str, float | None]" = {}               # the caps the approved plan carries
    said: dict[str, float] = {}                        # and the ones its text says
    for n, s, args, key in jobs:
        summary = (estimator.result(args, key, wait_s=wait_s, should_stop=should_stop) if estimator is not None
                   else {"state": "ERROR", "error": "this session cannot run the estimate"})
        entry: dict[str, Any] = {"step": n, "id": s.id, "model": b.model, "metered": True,
                                 "budget_usd": None if b.cap is None else round(float(b.cap), 2), **summary}
        mine = user.of(s) if user is not None else None
        if mine is not None:
            entry["user_cap_usd"] = mine              # carried to the next version of the plan (UserCaps)
        if summary.get("state") == "REUSED":
            entries.append(entry)
            continue
        stated = positive(s.settings.get(SETTING))
        if mine is not None:
            cap, source = (min(mine, budget) if budget is not None else mine), "user"
            caps[s.id] = mine
        elif summary.get("state") == "ESTIMATE":
            cap, source = retigene.approved_cap(summary["cost_usd"][1], budget), "estimate"
            caps[s.id] = cap
        elif budget is not None or stated is None:
            cap, source = budget, "budget"
            caps[s.id] = None                          # the run applies the budget's cap itself
        else:
            cap, source = stated, "plan"
        if cap is not None:
            said[s.id] = mine if mine is not None else cap
        entry.update(cap_usd=None if cap is None else round(cap, 2), cap_source=source)
        if ceiling_usd is not None:
            entry["ceiling_usd"] = round(float(ceiling_usd), 2)
        if summary.get("state") == "PENDING":
            entry["estimate_key"] = key           # filled in on the card when it comes back (follow_late)
        if summary.get("state") == "ESTIMATE" and cap is not None:
            entry["starts"] = summary["cost_usd"][1] <= cap + 1e-9
        entries.append(entry)
    return entries, _with_caps(doc_yaml, caps, said, user.costs if user is not None else ())


def _with_caps(doc_yaml: str, caps: "dict[str, float | None]", said: "dict[str, float]",
               shown: "Iterable[Mapping[str, Any]]") -> str:
    """The plan document with ``caps`` as its steps' ``max_cost_usd`` (None: the step has none) and the cap
    each step's text states set to ``said``. ``shown``: the earlier card's costs, whose cap a step without
    the setting states. ``doc_yaml`` itself when that changes nothing."""
    earlier = {str(e.get("id") or ""): e.get("cap_usd") for e in shown if isinstance(e, Mapping)}
    settings: dict[str, dict] = {}
    texts: dict[str, str] = {}
    for s in parse_plan_yaml(doc_yaml).steps:
        was = s.settings.get(SETTING)
        if s.id in caps and (was != caps[s.id] if caps[s.id] is not None else SETTING in s.settings):
            settings[s.id] = {SETTING: caps[s.id]}
        if s.id in said:
            old = was if was is not None else earlier.get(s.id)
            text = restate(s.text, said[s.id],
                           was=old if isinstance(old, (int, float)) and not isinstance(old, bool) else None)
            if text != s.text:
                texts[s.id] = text
    return with_settings(doc_yaml, settings, texts=texts) if settings or texts else doc_yaml


def late_entry(entry: dict, summary: dict) -> "dict | None":
    """The card's line for a curation whose estimate came back after its plan was shown: the estimate added,
    and the cap set from it by the same rule as on a card that had it in time. That is never more than the
    card showed, which was all that is left of the budget; a cap the user set stays. None when the line did
    not wait for it."""
    if entry.get("state") != "PENDING" or summary.get("state") not in ("ESTIMATE", "REUSED", "ERROR"):
        return None
    out = {**{k: v for k, v in entry.items() if k not in ("state", "error", "estimate_key", "starts")},
           **summary, "late": True}
    if summary["state"] == "REUSED":
        out.pop("cap_usd", None)
        out.pop("cap_source", None)
    elif summary["state"] == "ESTIMATE":
        if out.get("cap_source") != "user":
            out["cap_usd"] = retigene.approved_cap(summary["cost_usd"][1], positive(out.get("cap_usd")))
            out["cap_source"] = "estimate"
        out["starts"] = summary["cost_usd"][1] <= out["cap_usd"] + 1e-9
    return out


def fill_card(prompt: dict, doc_yaml: str, key: str, summary: dict) -> "tuple[dict, str] | None":
    """``(card, plan document)`` of a saved plan with the late estimate of ``key`` in the lines that waited for
    it and the cap it sets in their steps, or None when no line did (the card was answered, or replaced by a
    plan that does not wait for it)."""
    changed, costs = False, []
    caps: "dict[str, float | None]" = {}
    for entry in prompt.get("model_costs") or []:
        late = (late_entry(entry, summary)
                if isinstance(entry, dict) and entry.get("estimate_key") == key else None)
        changed = changed or late is not None
        costs.append(late if late is not None else entry)
        if late is not None and late.get("cap_source") == "estimate":
            caps[str(late.get("id") or "")] = late["cap_usd"]
    if not changed:
        return None
    said = {sid: cap for sid, cap in caps.items() if cap is not None}
    return {**prompt, "model_costs": costs}, _with_caps(doc_yaml, caps, said, prompt["model_costs"])


def follow_late(entries: "list[dict]", estimator: Estimator, fill: Callable[[str, dict], None]) -> int:
    """Have ``fill(key, summary)`` called when each estimate the card shows as not finished comes back (at
    once for one already back). Called once the card is saved, so a fill always finds it. How many."""
    keys = sorted({e["estimate_key"] for e in entries or []
                   if e.get("state") == "PENDING" and e.get("estimate_key")})
    for key in keys:
        estimator.on_done(key, lambda summary, k=key: fill(k, summary))
    return len(keys)


def curation_tool(catalog: "list[Any]") -> "tuple[Any, str] | None":
    """``(the run's curation tool, its server's release)``, or None when the run has no retigene-rag."""
    from ..agents.mcp_bridge import configured_servers

    for server in configured_servers():
        if server.name == retigene.SERVER:
            name = server.planner_name(retigene.CURATION)
            tool = next((t for t in catalog or [] if getattr(t, "name", "") == name), None)
            return (tool, server.version) if tool is not None else None
    return None
