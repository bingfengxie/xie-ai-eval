from __future__ import annotations

import json
import json as _json

import pytest

from com.ai.eval.domain.trace import Transcript
from com.ai.eval.evaluation import graders
from com.ai.eval.evaluation.graders import GraderContext, run_grader
from com.ai.eval.evaluation.scoring import compute_task_score


def make_transcript(steps: list[dict]) -> Transcript:
    transcript = Transcript(run_id="10", trial_id="20")
    for index, spec in enumerate(steps):
        transcript.add_step(
            spec.get("kind", "LLM"),
            name=spec.get("name", f"step-{index}"),
            input=spec.get("input"),
            output=spec.get("output"),
            error=spec.get("error"),
            duration_ms=spec.get("duration_ms", 1.0),
        )
    return transcript


def context(*, output="", transcript=None, files=None, trial=None, task=None) -> GraderContext:
    return GraderContext(
        task=task or {"id": "t1", "kinds": ["capability"], "input": "hi", "confirmation": ["确认"]},
        output=output,
        transcript=transcript or Transcript(),
        trial=trial or {"run_id": 10, "task_id": "t1", "trial_id": 20, "trial_index": 1},
        files=files or {},
        deterministic_timeout_s=5.0,
    )


def test_tool_calls_grader():
    transcript = make_transcript(
        [
            {"kind": "TOOL", "name": "create", "input": '{"budget": 1500, "name": "a"}', "error": None},
            {"kind": "TOOL", "name": "delete", "input": "{}", "error": "boom"},
        ]
    )
    config = {
        "type": "tool_calls",
        "required": [
            {"tool": "create", "params": {"budget": "<=2000", "name": "a"}},
            {"tool": "delete"},
        ],
    }
    result = run_grader(config, context(transcript=transcript))
    assert result["grader"] == "tool_calls"
    assert result["passed"] is False
    assert result["score"] == 0.0
    assert result["assertions"][0]["passed"] is True
    assert result["assertions"][1]["passed"] is False

    ok = run_grader(
        {"type": "tool_calls", "required": [{"tool": "create", "params": {"budget": "<=2000"}}]},
        context(transcript=transcript),
    )
    assert ok["passed"] is True and ok["score"] == 1.0


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload) if payload is not None else ""
        self.headers = {"content-type": "application/json"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def test_llm_rubric_grader_scores_fraction(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["payload"] = json
            judge_output = {
                "assertions": [
                    {"criterion": "c1", "passed": True, "reason": "ok"},
                    {"criterion": "c2", "passed": False, "reason": "missing"},
                ]
            }
            return _Resp(
                {
                    "choices": [{"message": {"content": _json.dumps(judge_output)}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                }
            )

    monkeypatch.setenv("MY_TEST_LLM_KEY", "test-key")
    monkeypatch.setattr(graders.httpx, "Client", FakeClient)
    config = {
        "type": "llm_rubric",
        "rubric": "Be accurate.",
        "assertions": ["c1", "c2"],
        "api_key": "${MY_TEST_LLM_KEY}",
        "model": "m1",
        "endpoint": "http://llm.local/v1",
    }
    transcript = make_transcript([{"kind": "TOOL", "name": "create", "output": "done"}])
    result = run_grader(config, context(output="answer", transcript=transcript))
    assert result["score"] == 0.5, result
    assert result["passed"] is False
    assert result["assertions"][0]["passed"] and not result["assertions"][1]["passed"]
    assert captured["url"] == "http://llm.local/v1/chat/completions"
    assert captured["payload"]["model"] == "m1"
    assert "Task input" in captured["payload"]["messages"][1]["content"]


def test_llm_rubric_grader_rubric_is_optional(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured["payload"] = json
            judge_output = {
                "assertions": [{"criterion": "c1", "passed": True, "reason": "ok"}]
            }
            return _Resp(
                {
                    "choices": [{"message": {"content": _json.dumps(judge_output)}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                }
            )

    monkeypatch.setenv("MY_TEST_LLM_KEY", "test-key")
    monkeypatch.setattr(graders.httpx, "Client", FakeClient)
    config = {
        "type": "llm_rubric",
        "assertions": ["c1"],
        "api_key": "${MY_TEST_LLM_KEY}",
        "model": "m1",
        "endpoint": "http://llm.local/v1",
    }
    result = run_grader(config, context(output="answer"))
    assert result["score"] == 1.0 and result["passed"] is True
    prompt = captured["payload"]["messages"][1]["content"]
    assert "Criteria:" in prompt
    assert "Rubric:" not in prompt


def test_llm_rubric_empty_output_and_judge_failure(monkeypatch):
    config = {"type": "llm_rubric", "rubric": "r", "assertions": ["c1"]}
    empty = run_grader(config, context(output=""))
    assert empty["score"] == 0.0 and "empty" in empty["reason"]

    class FailClient:
        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            raise RuntimeError("network down")

    monkeypatch.setenv("XIE_EVAL_LLM_API_KEY", "k")
    monkeypatch.setattr(graders.httpx, "Client", FailClient)
    failed = run_grader(config, context(output="answer"))
    assert failed["score"] == 0.0
    assert "judge model failed" in failed["reason"]


def test_response_check_grader():
    config = {
        "type": "response_check",
        "checks": [
            {"path": "$.code", "value": 0},
            {"path": "$.data.status", "value": "resolved"},
            {"path": "$.data.amount", "value": "<=100"},
        ],
    }
    ok = run_grader(config, context(output=json.dumps({"code": 0, "data": {"status": "resolved", "amount": 50}})))
    assert ok["passed"] is True and ok["score"] == 1.0

    partial = run_grader(config, context(output=json.dumps({"code": 1, "data": {"status": "resolved", "amount": 50}})))
    assert partial["passed"] is False and partial["score"] == 0.0

    invalid = run_grader(config, context(output="not json"))
    assert invalid["passed"] is False and invalid["score"] == 0.0
    assert len(invalid["assertions"]) == 3
    assert all(not a["passed"] for a in invalid["assertions"])


class FakeHTTPClient:
    response = _Resp({"data": [{"status": "active"}]})

    def __init__(self, timeout=None):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def request(self, method, url, **kwargs):
        FakeHTTPClient.last = (method, url, kwargs)
        return type(self).response


def test_state_check_http_source_templates_and_env(monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "tok123")
    monkeypatch.setattr(graders.httpx, "Client", FakeHTTPClient)
    config = {
        "type": "state_check",
        "sources": [
            {
                "source": {
                    "type": "http",
                    "method": "GET",
                    "url": "http://x/api/activities?name={{run_id}}-{{task_id}}-{{trial_id}}-{{trial_index}}",
                    "headers": {"Authorization": "Bearer ${TEST_TOKEN}"},
                },
                "checks": [{"path": "$.data[0].status", "value": "active"}],
            }
        ],
    }
    result = run_grader(config, context())
    assert result["passed"] is True and result["score"] == 1.0
    method, url, kwargs = FakeHTTPClient.last
    assert method == "GET"
    assert url == "http://x/api/activities?name=10-t1-20-1"
    assert kwargs["headers"]["Authorization"] == "Bearer tok123"


def test_state_check_http_error_fails_source(monkeypatch):
    class BadClient(FakeHTTPClient):
        response = _Resp({"error": "nope"}, status_code=500)

    monkeypatch.setattr(graders.httpx, "Client", BadClient)
    config = {
        "type": "state_check",
        "sources": [
            {
                "source": {"type": "http", "url": "http://x/api"},
                "checks": [{"path": "$.a", "value": 1}, {"path": "$.b", "value": 2}],
            }
        ],
    }
    result = run_grader(config, context())
    assert result["passed"] is False
    assert all("http status 500" in a["reason"] for a in result["assertions"])


def test_state_check_db_source_and_select_only(pg_dsn, monkeypatch):
    config = {
        "type": "state_check",
        "sources": [
            {
                "source": {"type": "db", "dsn": pg_dsn, "sql": "SELECT 1 AS status, 'active' AS state;"},
                "checks": [
                    {"path": "$.rows[0].state", "value": "active"},
                    {"path": "$.rowcount", "value": 1},
                ],
            }
        ],
    }
    result = run_grader(config, context())
    assert result["passed"] is True

    bad_sql = {
        "type": "state_check",
        "sources": [
            {
                "source": {"type": "db", "dsn": pg_dsn, "sql": "DELETE FROM target_system"},
                "checks": [{"path": "$.rows", "op": "exists"}],
            }
        ],
    }
    failed = run_grader(bad_sql, context())
    assert failed["passed"] is False
    assert "single SELECT" in failed["assertions"][0]["reason"]


def test_transcript_grader():
    transcript = make_transcript(
        [{"kind": "LLM"}, {"kind": "TOOL"}, {"kind": "LLM"}]
    )
    ok = run_grader({"type": "transcript", "max_turns": 2}, context(transcript=transcript))
    assert ok["passed"] is True and ok["score"] == 1.0
    fail = run_grader({"type": "transcript", "max_turns": 1}, context(transcript=transcript))
    assert fail["passed"] is False and fail["score"] == 0.0


def test_deterministic_tests():
    files = {
        "test_pass.py": (
            "def check(context):\n"
            "    assert context['trial']['run_id'] == '10'\n"
            "    assert context['task']['id'] == 't1'\n"
            "    return {'code': 0, 'msg': 'ok'}\n"
        ),
        "test_fail.py": "def check(context):\n    return {'code': 2, 'msg': 'bad state'}\n",
    }
    config = {"type": "deterministic_tests", "required": ["test_pass.py", "test_fail.py"]}
    transcript = make_transcript([{"kind": "TOOL", "name": "x", "output": "y"}])
    result = run_grader(config, context(output="out", transcript=transcript, files=files))
    assert result["passed"] is False and result["score"] == 0.0
    assert result["assertions"][0]["passed"] is True
    assert result["assertions"][1]["passed"] is False
    assert "bad state" in result["assertions"][1]["reason"]

    ok = run_grader(
        {"type": "deterministic_tests", "required": ["test_pass.py"]},
        context(output="out", transcript=transcript, files=files),
    )
    assert ok["passed"] is True and ok["score"] == 1.0

    missing = run_grader(
        {"type": "deterministic_tests", "required": ["missing.py"]},
        context(files=files),
    )
    assert missing["passed"] is False and "not found" in missing["assertions"][0]["reason"]


def test_deterministic_tests_timeout_and_bad_return():
    files = {
        "slow.py": "import time\ndef check(context):\n    time.sleep(2)\n    return {'code': 0, 'msg': 'ok'}\n",
        "bad.py": "def check(context):\n    return {'code': 0}\n",
        "no_fn.py": "x = 1\n",
    }
    ctx = context(files=files)
    ctx.deterministic_timeout_s = 0.3
    result = run_grader(
        {"type": "deterministic_tests", "required": ["slow.py", "bad.py", "no_fn.py"]},
        ctx,
    )
    reasons = {a["name"]: a["reason"] for a in result["assertions"]}
    assert "timeout" in reasons["slow.py"]
    assert "code" in reasons["bad.py"]
    assert "check(context) not found" in reasons["no_fn.py"]


def test_scoring_modes():
    items = [
        {"type": "a", "weight": 3},
        {"type": "b", "weight": 1},
    ]
    results = [
        {"grader": "a", "score": 1.0, "passed": True},
        {"grader": "b", "score": 0.5, "passed": False},
    ]
    passed, score = compute_task_score(results, items, {"mode": "binary"})
    assert passed is False and score == 0.0

    passed, score = compute_task_score(results, items, {"mode": "weighted", "threshold": 0.8})
    assert score == pytest.approx(0.875)
    assert passed is True

    passed, score = compute_task_score(results, items, {"mode": "hybrid", "threshold": 0.8})
    assert passed is False and score == pytest.approx(0.875)

    all_pass = [
        {"grader": "a", "score": 1.0, "passed": True},
        {"grader": "b", "score": 1.0, "passed": True},
    ]
    passed, score = compute_task_score(all_pass, items, {"mode": "binary"})
    assert passed is True and score == 1.0
    passed, score = compute_task_score(all_pass, items, {"mode": "hybrid", "threshold": 0.9})
    assert passed is True and score == pytest.approx(1.0)
