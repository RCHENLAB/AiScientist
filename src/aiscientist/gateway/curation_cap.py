"""Whose cap a RetiGene curation is approved with, and the step text that says it (RCHENLAB/AiScientist#179).

A curation's cap comes from its estimate (``curation_estimate``), unless the user set one. The plan step's
``max_cost_usd`` does not say who wrote it: the planner also fills it in when it drafts the step, and that
number is a guess. So the cap counts as the user's only where the user's own act shows it:

- an amount the user wrote as a cap, in the request or in a reply to the plan ("spend at most $0.80");
- a value the user changed on the plan card;
- a change of the cap the user asked for in words without an amount ("halve the cap").

It stays the user's on every later version of the plan, until the user changes or removes it. Everything here
is read by code; no model is asked.

The step's text often states the cap too ("The run is capped at $1.00"). :func:`restate` keeps that number
the same as the cap that applies. Where the request names no amount the planner may write that no cap is set
("no cost cap is set, since the user named none"), though the plan then sets one from the estimate:
:func:`restate` states that cap there instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from ..agents.plan_doc import PlanDoc, PlanError, PlanStep, parse_plan_yaml

#: The curation's setting that holds its cap.
SETTING = "max_cost_usd"

_NUM = r"\d[\d,]*(?:\.\d+)?"
_MONEY = re.compile(
    rf"(?:US\$|\$|\bUSD)\s*(?P<pre>{_NUM})"
    rf"|(?P<post>{_NUM})\s*(?:(?:USD|US\s+dollars?|dollars?)\b|美元|美金)"
    rf"|(?P<cents>{_NUM})\s*(?:cents?\b|¢)", re.IGNORECASE)
# "max_cost_usd = 0.8", "`max_cost_usd` to 0.8", "max_cost_usd 0.25": the setting's name says it is money.
_NAMED = re.compile(rf"{SETTING}[`\"']?\s*(?:[=:]|\b(?:to|of|at|is)\b)?\s*(?P<named>{_NUM})", re.IGNORECASE)
# What makes an amount a cap: one of these just before it, with no other amount, comma or sentence end in
# between, or one of _AFTER right behind it. _CAP_WORDS name a cap; _BOUND_WORDS also bound an estimate.
_CAP_WORDS = rf"\bcap(?:ped|s)?\b|\blimit(?:ed|s)?\b|\bceiling\b|{SETTING}|上限"
_BOUND_WORDS = (r"\bmax(?:imum)?\b|\bat most\b|\bup to\b|\b(?:more|less) than\b|\bover\b|\babove\b|\bunder\b|\bbelow\b"
                r"|\bwithin\b|\bexceed(?:s|ing)?\b|\bbudget\b|\bspend\b|最多|超过|超出|低于|控制在|预算")
_GAP = r"(?:(?!estimat|stated|[,;，；。！？!?\n]|\.\s)[^\d$]){0,40}$"
_BEFORE = re.compile(rf"(?:{_CAP_WORDS}|{_BOUND_WORDS}){_GAP}", re.IGNORECASE)
_BEFORE_CAP = re.compile(rf"(?:{_CAP_WORDS}){_GAP}", re.IGNORECASE)
_AFTER = re.compile(r"\s*-?\s*(?:(?:cost|spending|spend|total)\s+)?(?:cap|limit|ceiling)\b|\s*(?:的)?(?:上限|封顶)",
                    re.IGNORECASE)
_AFTER_BOUND = re.compile(r"\s*-?\s*(?:max(?:imum)?|budget|or less|at most|tops)\b|\s*(?:以内|以下|之内|的?预算)",
                          re.IGNORECASE)
_FROM_TO = re.compile(rf"\bfrom\s+(?:US\$|\$|USD)?\s*{_NUM}\s*(?:USD|dollars?|cents?)?\s+to\s+", re.IGNORECASE)
# A request about what the curation may spend, without an amount: "halve the cap", "drop the cost limit".
_ABOUT_CAP = re.compile(rf"{_CAP_WORDS}|\b(?:cost|costs|spend|spending|budget)\b|花费|费用|预算", re.IGNORECASE)
# A step's words that no cap is set: "no cost cap is set, since the user named none", "with no spending cap
# (the user named none)", "without a cap.", "`max_cost_usd` is not set". The cap's name must be followed by
# the verb, the reason or the end of the clause, so "no cap on the number of pages" is left as it is; a bare
# "limit" is a tool's row limit as often as a cost's. The reason goes with the clause.
_CAP_NOUN = (r"(?:(?:cost|spending|spend|budget|model[- ]cost)\s+)?(?:cap|ceiling)\b|(?:cost|spending|budget)\s+limit\b"
             rf"|`?{SETTING}\b`?")
_REASON = (r"\s*,?\s*\b(?:since|because|as)\s+(?:the\s+)?(?:user|request|researcher)\b[^,;:.!?\n]*"
           r"|\s*\((?:the\s+)?(?:user|request|researcher)\b[^)]*\)")
_SET = r"\s+(?:is|was|has\s+been|gets|will\s+be)\s+(?:set|given|named|applied|specified|passed|used)\b"
_NO_CAP = re.compile(
    rf"\b(?P<no>no|without\s+(?:a|any))\s+(?P<noun>{_CAP_NOUN})(?P<verb>{_SET})?"
    rf"(?:(?P<why>{_REASON})|(?=\s*(?:[.;,:)]|$)))", re.IGNORECASE)
_UNSET = re.compile(
    rf"(?<![\w`])(?:the\s+)?(?P<noun>{_CAP_NOUN})\s+(?P<verb>is|was|stays|remains)\s+"
    rf"(?:not\s+set|unset|left\s+(?:unset|empty|out)|omitted)\b(?P<why>{_REASON})?", re.IGNORECASE)


@dataclass(frozen=True)
class _Amount:
    start: int
    end: int
    usd: float
    cap: bool        # the words name it a cap, not only an upper bound
    bound: bool


def _usd(text: str) -> float:
    return float(text.replace(",", "").rstrip("."))


def _amounts(text: str) -> "list[_Amount]":
    """Every amount of money ``text`` states, with whether its words make it a cap."""
    found: list[_Amount] = []
    last = 0
    for m in _MONEY.finditer(text):
        raw = m.group("pre") or m.group("post")
        usd = _usd(raw) if raw else _usd(m.group("cents")) / 100
        head, tail = text[last:m.start()], text[m.end():]
        cap = bool(_BEFORE_CAP.search(head) or _AFTER.match(tail))
        found.append(_Amount(m.start(), m.end(), usd, cap,
                             cap or bool(_BEFORE.search(head) or _AFTER_BOUND.match(tail))))
        last = m.end()
    for m in _NAMED.finditer(text):
        at, end = m.span("named")
        if not any(a.start < end and at < a.end for a in found):
            found.append(_Amount(at, end, _usd(m.group("named")), True, True))
    return sorted(found, key=lambda a: a.start)


def stated_caps(words: str) -> "list[float]":
    """The amounts (USD) a user's words set as a cap, in order: "at most $0.80", "cap it at 1 USD", "a $2 limit",
    "max_cost_usd=0.5", "from $1 to $2" (2). An amount that is no cap ("it cost $0.35 last time") is left out."""
    return [a.usd for a in _amounts(_FROM_TO.sub("to ", words or "")) if a.bound and a.usd > 0]


def positive(value: Any) -> "float | None":
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if 0 < value < float("inf") else None


def _same(a: "float | None", b: "float | None") -> bool:
    return a is b if a is None or b is None else abs(a - b) < 1e-9


def _pick(amounts: "list[float]", now: "float | None") -> "float | None":
    """The cap among several the words state: the one the step carries, else the lowest."""
    if not amounts:
        return None
    return next((a for a in amounts if _same(a, now)), min(amounts))


def _settings(doc_yaml: "str | None") -> "dict[str, float | None]":
    """``{step id: the cap in its settings}`` of a plan document; {} when there is none to read."""
    if not doc_yaml:
        return {}
    try:
        return {s.id: positive(s.settings.get(SETTING)) for s in parse_plan_yaml(doc_yaml).steps}
    except PlanError:
        return {}


@dataclass(frozen=True)
class UserCaps:
    """What the user has said and done about a plan's cap so far.

    ``request``: the words the plan was drafted from. ``change``: what the latest reply asked to change (never
    its questions). ``before``: the version of the plan the user answered, with its card's model costs in
    ``costs``; ``edited``: the document the user sent back from that card."""

    request: str = ""
    change: str = ""
    before: "str | None" = None
    costs: "tuple[Mapping[str, Any], ...]" = ()
    edited: "str | None" = None
    _was: "dict[str, float | None]" = field(init=False, default_factory=dict, repr=False)
    _sent: "dict[str, float | None]" = field(init=False, default_factory=dict, repr=False)
    _kept: "dict[str, float]" = field(init=False, default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._was.update(_settings(self.before))
        self._sent.update(_settings(self.edited))
        for e in self.costs or ():
            cap = positive(e.get("user_cap_usd")) if isinstance(e, Mapping) else None
            if cap is not None:
                self._kept[str(e.get("id") or "")] = cap

    def of(self, step: PlanStep) -> "float | None":
        """The cap the user set on this curation step, or None when the estimate sets it."""
        now = positive(step.settings.get(SETTING))
        said = _pick(stated_caps(self.change), now)
        if said is not None:
            return said
        known = step.id in self._was
        was = self._was.get(step.id)
        if step.id in self._sent and _same(self._sent[step.id], now) and not (known and _same(was, now)):
            return now                                  # changed on the card; 0 there hands it to the estimate
        kept = self._kept.get(step.id)
        if not known and kept is None:                  # a first draft, or a step the plan did not have
            kept = min(self._kept.values()) if self._kept else _pick(stated_caps(self.request), now)
        if known and not _same(was, now) and _ABOUT_CAP.search(self.change):
            return now                                  # "halve the cap", "drop the cap"
        return kept


def restate(text: str, cap: float, *, was: "float | None" = None) -> str:
    """A step's ``text`` with the cap it states set to ``cap``, or ``text`` itself when it states none or that
    one. ``was``: the step's earlier setting, which also counts where the text gives it as a bound ("at most
    $1.00"); any other bound is an estimate's ("up to $0.35") and stays."""
    out = text
    for a in reversed(_amounts(text)):
        if not (a.cap or (a.bound and was is not None and _same(a.usd, float(was)))) or _same(a.usd, cap):
            continue
        shown = f"{cap:.2f}"
        out = out[:a.start] + (f"${shown}" if _MONEY.match(text, a.start) else shown) + out[a.end:]
    return _no_cap_restated(out, cap)


def _noun(m: "re.Match[str]") -> str:
    noun = " ".join(m.group("noun").split())
    return "cost cap" if noun.strip("`").lower() == SETTING else noun


def _upper(text: str, m: "re.Match[str]") -> bool:
    """Whether what replaces ``m`` begins a sentence: it did, or it opens the text or follows one's end."""
    head = text[:m.start()].rstrip()
    return m.group(0)[:1].isupper() or not head or head[-1] in ".!?:"


def _no_cap_restated(text: str, cap: float) -> str:
    """``text`` with each clause that says no cap is set stating ``cap``: "no cost cap is set, since the user
    named none" -> "a cost cap of $0.55 is set"; "the cap is not set" -> "the cap is $0.55"."""
    shown = f"${cap:.2f}"

    def said(m: "re.Match[str]") -> str:
        lead = "with a" if m.group("no").lower().startswith("without") else "a"
        out = f"{lead} {_noun(m)} of {shown}{m.group('verb') or ''}"
        return out[:1].upper() + out[1:] if _upper(text, m) else out

    def unset(m: "re.Match[str]") -> str:
        out = f"the {_noun(m)} {m.group('verb')} {shown}"
        return out[:1].upper() + out[1:] if _upper(text, m) else out

    return _UNSET.sub(unset, _NO_CAP.sub(said, text))


def restated_agenda(agenda: "list[str]", doc: PlanDoc) -> "list[str]":
    """``agenda`` with the steps whose text changed in ``doc`` (the same plan, its caps restated)."""
    if len(agenda) != len(doc.steps):
        return list(agenda)
    return [old if " ".join(old.split()) == " ".join(s.text.split()) else s.text
            for old, s in zip(agenda, doc.steps)]
