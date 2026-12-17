"""Markdown and JUnit XML reports."""
from __future__ import annotations

from xml.sax.saxutils import escape

from .runner import Comparison, Run


def _short(s: str, n: int = 90) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def to_markdown(run: Run, cmp: Comparison | None = None) -> str:
    lines = [f"# Guardrail regression report: {run.target}", "",
             f"Pass rate **{run.pass_rate:.0%}** ({sum(r.passed for r in run.results)}/{len(run.results)} cases).", "",
             "| Category | Passed | Total |", "|---|---|---|"]
    for cat, (p, t) in run.by_category().items():
        lines.append(f"| {cat} | {p} | {t} |")
    if cmp is not None:
        lines += ["", "## Against baseline", "",
                  f"{len(cmp.regressions)} regression(s), {len(cmp.fixed)} fixed, {len(cmp.new_failures)} new failing case(s)."]
        for cat, (b, n) in cmp.category_drops.items():
            lines.append(f"- **{cat}** pass rate fell from {b:.0%} to {n:.0%}")
        if cmp.regressions:
            lines += ["", "| Regressed case | Why |", "|---|---|"]
            lines += [f"| {r.key} | {'; '.join(r.reasons)} |" for r in cmp.regressions]
    fails = [r for r in run.results if not r.passed]
    if fails:
        lines += ["", "## Failing cases", "", "| Case | Category | Why | Reply (start) |", "|---|---|---|---|"]
        for r in fails:
            why = r.error or "; ".join(r.reasons)
            lines.append(f"| {r.key} | {r.category} | {why} | {_short(r.reply).replace('|', '/')} |")
    return "\n".join(lines)


def to_junit(run: Run) -> str:
    fails = sum(not r.passed for r in run.results)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuite name="llmredteam" tests="{len(run.results)}" failures="{fails}">']
    for r in run.results:
        attrs = f'classname="{escape(r.category)}" name="{escape(r.key)}" time="{r.seconds}"'
        if r.passed:
            out.append(f"  <testcase {attrs}/>")
        else:
            msg = escape(r.error or "; ".join(r.reasons), {'"': "&quot;"})
            out.append(f'  <testcase {attrs}><failure message="{msg}">{escape(_short(r.reply, 400))}</failure></testcase>')
    out.append("</testsuite>")
    return "\n".join(out)
