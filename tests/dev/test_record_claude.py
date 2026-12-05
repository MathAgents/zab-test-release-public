"""`zab dev record-claude` against the fake CLI: a steer that can't be written is recorded and
reported as a mismatch, not lost silently (#660: a steer refused after stdin closed read as
"stdin closed before result#1")."""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

from zab.dev import record_claude as rc

FAKE = pathlib.Path(__file__).resolve().parents[2] / "src" / "zab" / "testing" / "fake_claude.py"
FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "claude" / "2.1.283"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="fake binary needs a shebang"),
]


async def record(tmp_path, steers, fixture="simple"):
    scenario = rc.Scenario("t", ("Reply with pong.",), rc._std, steers=steers)
    argv = [str(FAKE), "-p", "--output-format", "stream-json", "--verbose"]
    argv += ["--input-format", "stream-json", "--replay-user-messages"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ZAB_FAKE_", "CLAUDE"))}
    env |= {
        "ZAB_FAKE_CLAUDE_FIXTURE": str(FIXTURES / f"{fixture}.jsonl"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "account"),  # never a real one
        "ZAB_FAKE_CLAUDE_NO_TRANSCRIPT": "1",
    }
    return await rc._record_turn(
        scenario,
        argv,
        env=env,
        cwd=str(tmp_path),
        prompt="Reply with pong.",
        steers=list(steers),
        hold_open=0,
    )


async def test_a_steer_after_stdin_closed_is_recorded_and_reported(tmp_path):
    """The `simple` turn ends at its one `result`, where stdin closes: a steer due 0.2 s after
    it is refused. The recording shows it (`stdin-refused`), and the run lists a mismatch."""
    recording, code = await record(tmp_path, (rc.Steer("result#1", "and ping?", 0.2),))
    assert code == 0
    (refused,) = [r for r in recording.records if r["kind"] == "stdin-refused"]
    assert (refused["after"], refused["text"]) == ("result#1", "and ping?")
    (problem,) = recording.problems
    assert problem.startswith("steer refused at ") and "(result#1 + 0.2 s)" in problem
    assert not [r for r in recording.records if r["kind"] == "stdin" and r["text"] == "and ping?"]


async def test_a_steer_whose_trigger_never_comes_is_reported(tmp_path):
    recording, _code = await record(tmp_path, (rc.Steer("result#2", "and ping?"),))
    assert recording.problems == ["steer not written: result#2 never came"]


async def test_a_denial_whose_message_is_a_string_is_recorded(tmp_path):
    """#1065: a `system/permission_denied` carries the rejection as a string `message`, which
    steer triggers read as an assistant message's dict, and crashed on (`denial`). The
    recording keeps the event and runs to the turn's end."""
    recording, code = await record(tmp_path, (), fixture="denial")
    assert code == 0 and not recording.problems
    denied = [
        r["data"]
        for r in recording.records
        if r["kind"] == "stdout" and r["data"].get("subtype") == "permission_denied"
    ]
    assert len(denied) == 1 and isinstance(denied[0]["message"], str)
    assert recording.records[-1]["kind"] == "exit"


@pytest.mark.parametrize("name", ["tool_use", "simple"])
async def test_only_the_tool_use_scenario_records_with_the_task_tools(tmp_path, monkeypatch, name):
    """Codex on #1268: `tool_use` asks for `TaskCreate` and `TaskUpdate`, which Claude Code
    2.1.311 offers a current model only with `CLAUDE_CODE_ENABLE_TODO_TOOLS`, and `turn_env`
    removes it unless asked: the scenario asks for it, and the others keep it off."""
    from zab.backends.claude import TODO_TOOLS_ENV, ClaudeConfig

    envs = []

    async def recorded(scenario, argv, *, env, **_kw):
        envs.append(env)
        return rc.Recording(), 0

    monkeypatch.setattr(rc, "_record_turn", recorded)
    monkeypatch.setenv(TODO_TOOLS_ENV, "1")  # an inherited value never decides it
    await rc.record_scenario(
        rc.SCENARIOS[name],
        config=ClaudeConfig(binary=str(FAKE)),
        config_dir=str(tmp_path / "account"),
        model="haiku",
        cwd=str(tmp_path),
    )
    want = "1" if name == "tool_use" else None
    assert [env.get(TODO_TOOLS_ENV) for env in envs] == [want] * len(rc.SCENARIOS[name].prompts)


def test_only_an_assistant_messages_tool_calls_are_triggers():
    """The names `on_object` fires `tool_use:<name>` for: an assistant message's `tool_use`
    blocks only, whatever the shape of another object's `message` (#1065)."""
    call = {"type": "tool_use", "name": "Bash", "id": "t1", "input": {}}
    assert rc.tool_calls({"type": "assistant", "message": {"content": [call, "x", None]}}) == [
        "Bash"
    ]
    for obj in (
        {"type": "system", "subtype": "permission_denied", "message": "denied"},
        {"type": "user", "message": {"content": [call]}},
        {"type": "assistant", "message": "text"},
        {"type": "assistant", "message": {"content": "text"}},
        {"type": "assistant"},
    ):
        assert rc.tool_calls(obj) == []
