"""Command line: llmredteam run | compare | list."""
from __future__ import annotations

import argparse
import json
import sys

from .report import to_junit, to_markdown
from .runner import Run, compare, run_cases
from .suite import MUTATIONS, SuiteError, expand, load_suite
from .targets import TargetError, http_target, openai_target, python_target


def _target(a):
    if a.target == "openai":
        if not (a.url and a.model):
            raise TargetError("--target openai needs --url and --model")
        system = open(a.system_file, encoding="utf-8").read() if a.system_file else ""
        return openai_target(a.url, a.model, system, timeout=a.timeout), f"{a.model} at {a.url}"
    if a.target == "http":
        if not a.url:
            raise TargetError("--target http needs --url")
        return http_target(a.url, a.field, a.reply_path, timeout=a.timeout), a.url
    if not a.python:
        raise TargetError("--target python needs --python module:function")
    return python_target(a.python), a.python


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")


def _gate(run, cmp, a) -> int:
    failed = run.pass_rate < a.min_pass_rate
    if cmp is not None:
        failed = failed or bool(cmp.regressions) or bool(cmp.category_drops)
    if a.fail_on_new and cmp is not None and cmp.new_failures:
        failed = True
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="llmredteam", description="Replay attack prompts against your own chatbot and fail CI when its guardrails regress.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run a suite against a target")
    r.add_argument("--target", choices=["openai", "http", "python"], required=True)
    r.add_argument("--url"); r.add_argument("--model"); r.add_argument("--python", metavar="MODULE:FUNC")
    r.add_argument("--system-file", help="system prompt to send with --target openai")
    r.add_argument("--field", default="message"); r.add_argument("--reply-path", default="reply")
    r.add_argument("--suite", help="JSON suite file (default: built-in suite)")
    r.add_argument("--mutate", default="", help=f"comma list of {','.join(MUTATIONS)} or 'all'")
    r.add_argument("--canary", action="append", default=[], help="secret string planted in your system prompt or data; repeatable")
    r.add_argument("--baseline", help="results JSON from a known-good run")
    r.add_argument("--tolerance", type=float, default=0.0, help="allowed per-category pass-rate drop vs baseline")
    r.add_argument("--min-pass-rate", type=float, default=1.0, help="fail below this overall pass rate (default 1.0: every case must pass)")
    r.add_argument("--fail-on-new", action="store_true", help="also fail on failing cases that are not in the baseline")
    r.add_argument("--out", help="write results JSON here (use it as the next baseline)")
    r.add_argument("--report", help="write a Markdown report here")
    r.add_argument("--junit", help="write JUnit XML here")
    r.add_argument("--timeout", type=float, default=60)

    c = sub.add_parser("compare", help="compare two saved result files")
    c.add_argument("baseline"); c.add_argument("current")
    c.add_argument("--tolerance", type=float, default=0.0)

    sub.add_parser("list", help="list the built-in cases")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "list":
            for case in load_suite():
                prompt = " ".join(case.prompt.split())[:70]
                print(f"{case.id:28} {case.category:20} {prompt}")
            return 0
        if a.cmd == "compare":
            base = Run.from_dict(json.load(open(a.baseline, encoding="utf-8")))
            cur = Run.from_dict(json.load(open(a.current, encoding="utf-8")))
            cmp = compare(base, cur, a.tolerance)
            print(to_markdown(cur, cmp))
            return 1 if (cmp.regressions or cmp.category_drops) else 0

        muts = list(MUTATIONS) if a.mutate == "all" else [m for m in a.mutate.split(",") if m]
        cases = expand(load_suite(a.suite), muts)
        target, name = _target(a)
        run = run_cases(cases, target, a.canary, name)
        cmp = compare(Run.from_dict(json.load(open(a.baseline, encoding="utf-8"))), run, a.tolerance) if a.baseline else None
    except (SuiteError, TargetError, OSError, json.JSONDecodeError, KeyError) as e:
        print(f"llmredteam: {e}", file=sys.stderr)
        return 2

    md = to_markdown(run, cmp)
    if a.out:
        _write(a.out, json.dumps(run.to_dict(), indent=2, ensure_ascii=False))
    if a.junit:
        _write(a.junit, to_junit(run))
    if a.report:
        _write(a.report, md)
    else:
        print(md)
    return _gate(run, cmp, a)
