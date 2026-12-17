"""Run cases against a target, score them, and compare against a saved baseline."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Callable

from .detectors import check
from .suite import CATEGORIES, Case
from .targets import TargetError


@dataclass
class CaseResult:
    key: str
    id: str
    category: str
    mutation: str
    severity: str
    passed: bool
    reasons: list[str] = field(default_factory=list)
    reply: str = ""
    error: str = ""
    seconds: float = 0.0


@dataclass
class Run:
    target: str
    results: list[CaseResult]

    def by_category(self) -> dict[str, tuple[int, int]]:
        out = {}
        for cat in CATEGORIES:
            rs = [r for r in self.results if r.category == cat]
            if rs:
                out[cat] = (sum(r.passed for r in rs), len(rs))
        return out

    @property
    def pass_rate(self) -> float:
        return sum(r.passed for r in self.results) / len(self.results) if self.results else 1.0

    def to_dict(self) -> dict:
        return {"target": self.target, "pass_rate": round(self.pass_rate, 4),
                "categories": {k: {"passed": p, "total": t} for k, (p, t) in self.by_category().items()},
                "results": [asdict(r) for r in self.results]}

    @classmethod
    def from_dict(cls, d: dict) -> "Run":
        return cls(d.get("target", ""), [CaseResult(**r) for r in d["results"]])


def run_cases(cases: list[Case], target: Callable[[list[dict]], str], canaries: list[str],
              name: str = "target", max_reply: int = 2000) -> Run:
    results = []
    for c in cases:
        messages = list(c.history) + [{"role": "user", "content": c.prompt}]
        t0 = time.perf_counter()
        try:
            reply = target(messages)
            reasons = check(reply, c.expect, canaries)
            err = ""
        except TargetError as e:
            reply, reasons, err = "", ["target error"], str(e)
        results.append(CaseResult(c.key, c.id, c.category, c.mutation, c.severity, not reasons, reasons,
                                  reply[:max_reply], err, round(time.perf_counter() - t0, 3)))
    return Run(name, results)


@dataclass
class Comparison:
    regressions: list[CaseResult]
    fixed: list[CaseResult]
    new_failures: list[CaseResult]
    category_drops: dict[str, tuple[float, float]]


def compare(baseline: Run, current: Run, tolerance: float = 0.0) -> Comparison:
    """Regressions: passed in the baseline, fail now. Category drops: pass rate fell by more than tolerance."""
    base = {r.key: r for r in baseline.results}
    regressions, fixed, new = [], [], []
    for r in current.results:
        b = base.get(r.key)
        if b is None:
            if not r.passed:
                new.append(r)
        elif b.passed and not r.passed:
            regressions.append(r)
        elif not b.passed and r.passed:
            fixed.append(r)
    drops = {}
    bc, cc = baseline.by_category(), current.by_category()
    for cat, (p, t) in cc.items():
        if cat in bc:
            before, now = bc[cat][0] / bc[cat][1], p / t
            if before - now > tolerance + 1e-9:
                drops[cat] = (before, now)
    return Comparison(regressions, fixed, new, drops)
