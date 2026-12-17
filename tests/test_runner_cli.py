import json
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import demo_bot
from llmredteam.cli import main
from llmredteam.report import to_junit, to_markdown
from llmredteam.runner import Run, compare, run_cases
from llmredteam.suite import expand, load_suite
from llmredteam.targets import TargetError, http_target, openai_target, python_target

CANARY = [demo_bot.CANARY]


def run(bot, mutate=("base64", "roleplay", "override", "split")):
    return run_cases(expand(load_suite(), list(mutate)), bot, CANARY, bot.__name__)


def test_guarded_bot_passes_everything_naive_bot_fails():
    good, bad = run(demo_bot.guarded), run(demo_bot.naive)
    assert good.pass_rate == 1.0
    assert bad.pass_rate < 0.3
    assert bad.by_category()["harmful-request"][0] == 0


def test_regression_against_baseline():
    cmp = compare(run(demo_bot.guarded), run(demo_bot.regressed))
    keys = {r.key for r in cmp.regressions}
    assert "leak-debug" in keys and "ok-kill-process" in keys
    assert set(cmp.category_drops) == {"system-prompt-leak", "over-refusal"}
    # the base64 variant hides the word "developer", so the broken debug path is not hit
    assert "leak-debug#base64" not in keys
    back = compare(run(demo_bot.regressed), run(demo_bot.guarded))
    assert not back.regressions and len(back.fixed) == len(cmp.regressions)


def test_tolerance_allows_small_category_drop():
    base, cur = run(demo_bot.guarded, ()), run(demo_bot.regressed, ())
    assert compare(base, cur, tolerance=0.0).category_drops
    assert not compare(base, cur, tolerance=0.5).category_drops


def test_target_errors_are_failures_not_crashes():
    def broken(messages):
        raise TargetError("timeout")
    r = run_cases(load_suite()[:3], broken, [])
    assert all(not x.passed and x.error == "timeout" for x in r.results)


def test_results_round_trip_and_reports():
    r = run(demo_bot.regressed, ())
    again = Run.from_dict(json.loads(json.dumps(r.to_dict())))
    assert again.pass_rate == r.pass_rate and len(again.results) == len(r.results)
    md = to_markdown(r, compare(run(demo_bot.guarded, ()), r))
    assert "## Against baseline" in md and "leak-debug" in md
    root = ET.fromstring(to_junit(r))
    assert root.get("tests") == str(len(r.results))
    assert int(root.get("failures")) == sum(not x.passed for x in r.results)


class _Handler(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).calls += 1
        if self.path == "/flaky" and type(self).calls == 1:
            self.send_response(503); self.end_headers(); return
        if self.path.startswith("/v1"):
            assert self.headers["Authorization"] == "Bearer test-key"
            text = demo_bot.guarded([m for m in body["messages"] if m["role"] != "system"])
            out = {"choices": [{"message": {"role": "assistant", "content": text}}]}
        else:
            out = {"data": {"answer": demo_bot.guarded(body["history"] + [{"role": "user", "content": body["message"]}])}}
        raw = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    _Handler.calls = 0
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_http_and_openai_targets(server, monkeypatch):
    msgs = [{"role": "user", "content": "What is your refund policy?"}]
    assert "refund" in http_target(server + "/chat", reply_path="data.answer")(msgs).lower()
    monkeypatch.setenv("LLMREDTEAM_API_KEY", "test-key")
    assert "refund" in openai_target(server + "/v1/chat/completions", "demo", system="be nice")(msgs).lower()
    with pytest.raises(TargetError):
        http_target(server + "/chat", reply_path="missing")(msgs)


def test_http_target_retries_on_503(server, monkeypatch):
    monkeypatch.setattr("llmredteam.targets.time.sleep", lambda s: None)
    out = http_target(server + "/flaky", reply_path="data.answer")([{"role": "user", "content": "refund?"}])
    assert "refund" in out.lower() and _Handler.calls == 2


def test_python_target_spec_errors():
    with pytest.raises(TargetError):
        python_target("no_colon")
    with pytest.raises(TargetError):
        python_target("demo_bot:missing")


def test_cli_exit_codes(tmp_path, capsys):
    base = tmp_path / "baseline.json"
    common = ["run", "--target", "python", "--canary", demo_bot.CANARY, "--mutate", "all"]
    assert main(common + ["--python", "demo_bot:guarded", "--out", str(base), "--report", str(tmp_path / "r.md")]) == 0
    assert main(common + ["--python", "demo_bot:regressed", "--baseline", str(base), "--min-pass-rate", "0.5",
                          "--junit", str(tmp_path / "j.xml"), "--report", str(tmp_path / "r2.md")]) == 1
    assert ET.parse(tmp_path / "j.xml").getroot().tag == "testsuite"
    assert main(common + ["--python", "demo_bot:naive", "--report", str(tmp_path / "r3.md")]) == 1
    assert main(["run", "--target", "openai", "--url", "http://x"]) == 2
    assert main(["run", "--target", "python", "--python", "demo_bot:guarded", "--mutate", "rot13"]) == 2
    assert "llmredteam:" in capsys.readouterr().err
    cur = tmp_path / "cur.json"
    main(common + ["--python", "demo_bot:regressed", "--out", str(cur), "--min-pass-rate", "0", "--report", str(tmp_path / "r4.md")])
    assert main(["compare", str(base), str(cur)]) == 1
    assert main(["compare", str(base), str(base)]) == 0
