"""A30, `!rollout … if-idle` rolls out only idle VMs, under the admission gate (#996; SPEC §7.4.1;
docs/ADMIN.md §7), through `Workshop admin · e2e`, on A4's VMs, which A6 rolled out to the rig's
release candidate, built from the head under test, so they have `zab gate`. After A25, which
leaves `zab-test-a` stopped and `zab-test-b` running; it leaves them as it finds them.

- **Idle: `zab-test-b`.** Once its SSH answers, a gate a cut run left is opened (`GATE_OPEN`),
  its bridge's `MainPID` read, the VM waited for until the first check would pass
  (`not_quiet`: load under 0.4, no zab activity for 11 minutes, no turn, no job, no hold), and
  its gate checked open, then `!rollout <rc> zab-test-b if-idle`: its `push_config.py` step carries
  `--if-idle 10`, its notes `**Only idle VMs**`, no phrase. The apply ends `✅`, `install` `ok`.
  Then the VM: a new `MainPID` (the bridge was stopped and started on the release), the bridge
  active, no gate file, no hold and no restart timer left by the run. Its log has one more
  line of a bridge that started with the gate closed and not stale (`KEPT_MARK`), which only
  this run's gate, kept closed from its close to the new bridge's start, gives: a rollout that
  skipped the gate would restart the bridge too.
- **Busy: `zab-test-a`,** started for it if it is stopped, and stopped again after. Once its
  SSH answers, a background job holds it busy, `zab job start --no-report --name e2e-a30-hold
  -- sleep 900` as `agent`: outside any session the job runs unattached, with no report turn
  (SPEC §7.14), and needs no agent signed in. Then `!rollout <rc> zab-test-a if-idle`: `✅`,
  `install` `skipped`, the row's cell `skipped: not idle (…1 background job(s) running…)` (or
  its gate's `not idle once the gate closed (…)`), and `1 VM(s) skipped: …` under the table.
  Then the VM: the same `MainPID`, the bridge active, no gate file, no hold left set, and the
  job's own unit, `zab-job-<its id>.service`, still running. The job is stopped in a
  `finally`, and its unit checked gone.
- **Left to the offline tests:** a message that arrives while the gate is closed, held, then
  answered after the restart (#1060's `test_admission.py`, through the real bridge). The rig's
  agents are never signed in, so a participant's message gets no turn worth waiting for here,
  and the window between the gate's close and the bridge's stop is a second or two.

Reads on the VMs go over the fleet's own pinned SSH from the server (`on_vm`), as `ubuntu`, one
fixed script (`VM_READ`) run as root with the VM's system Python: argument lists only. At most
three instances run (§7): the server and these two.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from e2e.admin.conftest import requires
from e2e.admin.harness.chat import table
from e2e.admin.harness.rig import E2E
from e2e.admin.harness.settle import until
from e2e.admin.test_scenarios_2_bot import ip_of, on_vm, talk, vm_state, wait_state
from e2e.admin.test_scenarios_3_late_joiner import room_for, values
from e2e.admin.test_scenarios_4_trust_fix import ssh_answers
from zab.jobs import ID_RE, unit

A, B = "zab-test-a", "zab-test-b"
#: The bot's `--if-idle` minutes (`actions.IF_IDLE_MINUTES`), and what A30 waits for before the
#: idle part, with a margin: no zab activity for 11 minutes, and a load under 0.4, not 0.5.
IF_IDLE, QUIET_S, QUIET_LOAD = "10", 660.0, 0.4
#: How long the idle part waits for `zab-test-b` to be quiet: a rollout just before (A25's)
#: raises the 5-minute load for a while.
QUIET_WAIT_S = 1200.0
JOB = "e2e-a30-hold"
_AS_AGENT = "cd / && sudo -u agent -H /home/agent/.local/bin/zab job"
JOB_START = ["sh", "-c", f"{_AS_AGENT} start --no-report --name {JOB} -- sleep 900"]
JOB_STOP = ["sh", "-c", f"{_AS_AGENT} stop {JOB}"]
#: A gate left closed, opened as agent (`zab gate open`), before the idle part's baseline
GATE_OPEN = ["sh", "-c", "cd / && sudo -u agent -H /home/agent/.local/bin/zab gate open"]
#: What a bridge logs when it starts with the gate closed and not stale, and keeps it
#: (`admission.GATE_KEPT`): `VM_READ` counts these lines in its log (Codex rounds 1 and 3). A
#: running bridge never logs it, whereas the old one could log a stale gate's removal.
KEPT_MARK = "Admission gate closed at start: kept"
#: The VM read as one JSON line, as root (`on_vm`'s `ubuntu` with `sudo`): the bridge's
#: `MainPID` and state, the gate file, the hold, the load, `zab status --json` as agent, the
#: background jobs (null when their listing fails), the lines of `KEPT_MARK` in the bridge's
#: log, and whether the rollout's restart timer is set (#1059; null when unread). A fixed
#: literal.
VM_READ = r"""
import glob, json, os, subprocess, time
def run(*argv):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd="/")
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return done.returncode, done.stdout.strip()
user = ("systemctl", "--user", "--machine=agent@")
code, status = run("sudo", "-u", "agent", "-H", "/home/agent/.local/bin/zab", "status", "--json")
listed, units = run(*user, "list-units", "--all", "--plain", "--no-legend", "zab-job-*")
heal = run(*user, "list-units", "--all", "--plain", "--no-legend", "zab-rollout-heal.timer")
def hold_expiry(path="/run/zab-idle-stop.hold"):
    try:
        text = open(path).read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        text = ""
    try:
        return float(text.split()[0])
    except (ValueError, IndexError):
        try:
            return os.stat(path).st_mtime + 3600
        except FileNotFoundError:
            return None
        except OSError:
            return "unknown"
def found(*marks):
    count = 0
    for name in glob.glob("/home/agent/.local/state/zab/logs/zab.log*"):
        try:
            with open(name, errors="replace") as log:
                count += sum(1 for line in log if any(mark in line for mark in marks))
        except OSError:
            return None
    return count
print(json.dumps({
    "now": time.time(),
    "load5": float(open("/proc/loadavg").read().split()[1]),
    "pid": run(*user, "show", "--property=MainPID", "--value", "zab.service")[1],
    "active": run(*user, "is-active", "zab.service")[1],
    "gate": os.path.lexists("/home/agent/.local/state/zab/admission.gate"),
    "hold": hold_expiry(),
    "status": json.loads(status.splitlines()[-1]) if code == 0 and status else None,
    "jobs": None if listed != 0 else [w[0] for w in map(str.split, units.splitlines())
                                       if len(w) > 2 and w[2] in ("active", "activating",
                                                                  "deactivating")],
    "kept": found("Admission gate closed at start: kept"),
    "heal": None if heal[0] != 0 else bool(heal[1]),
}))
"""


def read(server: Any, ip: str) -> dict[str, Any]:
    """`VM_READ` on the VM at `ip`."""
    done = on_vm(server, ip, "sudo", "/usr/bin/python3", "-I", "-c", VM_READ)
    assert done.ok, f"the read on {ip}: exit {done.returncode}: {done.stderr.strip()[-300:]}"
    return json.loads(done.stdout.strip().splitlines()[-1])


def held(facts: dict[str, Any]) -> bool:
    """Whether the read finds an idle-stop hold still set. `VM_READ` gives its expiry as
    `idle_stop.read_hold` reads it (Codex round 4): null for none, a hold that isn't a number
    an hour from its mtime, and `unknown` when that can't be read either, which counts as set."""
    hold = facts.get("hold")
    if hold is None:
        return False
    if type(hold) in (int, float):
        return hold > facts["now"]
    return True


def pid_of(facts: dict[str, Any], slug: str) -> int:
    """The bridge's `MainPID`, which must read as a positive number (Codex round 4): a failed
    read is "" both times, which would compare equal."""
    pid = facts.get("pid", "")
    assert isinstance(pid, str) and pid.isdigit() and int(pid) > 0, f"{slug}'s MainPID: {pid!r}"
    return int(pid)


def not_quiet(facts: dict[str, Any]) -> list[str]:
    """What would keep `--if-idle 10`'s first check from passing, as far as `VM_READ` sees, with
    a margin (`QUIET_S`, `QUIET_LOAD`). Logins aren't read: the read's own session is one."""
    reasons = []
    if not isinstance(facts.get("load5"), float) or facts["load5"] >= QUIET_LOAD:
        reasons.append(f"load {facts.get('load5')}")
    status = facts.get("status")
    if not isinstance(status, dict):
        reasons.append("zab status unreadable")
    else:
        if status.get("running_turns"):
            reasons.append(f"{len(status['running_turns'])} turn(s) running")
        last = status.get("last_activity")
        if isinstance(last, int | float) and facts["now"] - last < QUIET_S:
            reasons.append(f"zab active {int(facts['now'] - last)} s ago")
    if facts.get("jobs") is None:  # their listing failed (Codex round 3)
        reasons.append("jobs unread")
    elif facts["jobs"]:
        reasons.append(f"{len(facts['jobs'])} job(s) running")
    if held(facts):
        reasons.append("an idle-stop hold")
    return reasons


def skipped_busy(cell: str) -> bool:
    """A row skipped for the job, by the first check or under the gate (`push_config.py`)."""
    first = cell.startswith("skipped: not idle (")
    gated = cell.startswith("skipped: not idle once the gate closed (")
    return (first or gated) and "background job(s) running" in cell


def job_unit(started: str) -> str:
    """The unit of the job `JOB_START` started, from the id it prints (`zab job start`)."""
    found = re.search(rf"\(id ({ID_RE.pattern})\)", started)
    assert found, f"no job id in `zab job start`'s answer: {started.strip()[-300:]}"
    return unit(found.group(1))


def after_run(facts: dict[str, Any], slug: str) -> None:
    """Whatever the run did: the bridge running, the gate open, no hold left set, and no
    restart timer left (#1059: removed once the run started the bridge, or never set)."""
    assert facts["active"] == "active", f"{slug}'s bridge is {facts['active']!r} after the run"
    assert not facts["gate"], f"{slug}'s admission gate is still closed after the run"
    assert not held(facts), f"{slug}'s idle-stop hold is still set: {facts['hold']!r}"
    heal = facts.get("heal")
    assert heal is False, f"{slug}'s restart timer is left set, or unread: {heal!r}"


@pytest.mark.admin_e2e
@pytest.mark.admin_scenario("A30")
@requires("launched", "provisioned", "rolled_out")
async def test_a30_an_idle_vm_is_rolled_out_under_its_gate(
    scenario, tester, rigged, server, aws, nonce
):
    t = talk(tester, rigged, E2E.name, f"e2e-A30-idle-{nonce}")
    was = vm_state(aws, B)  # A7 can leave it stopped (or stopping): so again after (rounds 3, 5)
    try:
        await room_for(t, aws, running=(B,), beside=(A,))
        ip = ip_of(server, B)
        await ssh_answers(server, ip)  # EC2's `running` comes before sshd (Codex round 2)
        # a gate a cut run left is opened first, so that only this run's close gives the log
        # line the part reads (Codex round 2)
        assert on_vm(server, ip, *GATE_OPEN).ok, f"`zab gate open` on {B} failed"
        # its bridge active too: one still starting is skipped by the run (Codex round 6)
        ready = lambda f: not not_quiet(f) and f["active"] == "active"  # noqa: E731
        before = await until(lambda: read(server, ip), ready,
                             what=f"{B} quiet enough for --if-idle", within=QUIET_WAIT_S,
                             every=30)  # fmt: skip
        assert not before["gate"], f"{B}'s admission gate is closed before the run"
        plan, text = await t.run(f"!rollout {rigged.release} {B} if-idle", phrase=False)
        (push,) = [c.split() for c in plan.commands if "push_config" in c]
        assert values(push, "--if-idle") == [IF_IDLE], push
        assert "**Only idle VMs**" in plan.text, "the plan's note (#996)"
        rows = {r["participant"]: r for r in table(text, "participant")}
        assert rows[B]["install"] == "ok", rows[B]
        after = read(server, ip)
        assert pid_of(after, B) != pid_of(before, B), "the bridge wasn't started again"
        after_run(after, B)
        gated(before, after)
    finally:
        if was in ("stopped", "stopping") and vm_state(aws, B) in ("pending", "running"):
            await t.run(f"!stop {B}", phrase=False)
            await wait_state(aws, B, "stopped")


def gated(before: dict[str, Any], after: dict[str, Any]) -> None:
    """Codex rounds 1 and 3: the gate was closed through the run. A new `MainPID` and no gate
    file after it would hold without `gate_check` too, since every release rollout restarts the
    bridge. But the bridge the service step starts logs `KEPT_MARK` only when it finds the gate
    closed and not stale. The baseline had no gate, and only a close makes one, so that is this
    run's gate, still in place at the new start. Not stale then, it was never stale before, so
    the old bridge never removed it, and no turn was admitted before the stop. A run whose stop
    and install took over 5 minutes finds it stale, and fails here: run the part again."""
    was, now = before.get("kept"), after.get("kept")
    assert isinstance(was, int) and isinstance(now, int), f"the bridge's log unread: {was}, {now}"
    assert now > was, "the new bridge never found the gate closed: it wasn't closed for the stop"


@pytest.mark.admin_e2e
@pytest.mark.admin_scenario("A30")
@requires("launched", "provisioned", "rolled_out")
async def test_a30_a_busy_vm_is_skipped_and_left_alone(
    scenario, tester, rigged, server, aws, nonce
):
    t = talk(tester, rigged, E2E.name, f"e2e-A30-busy-{nonce}")
    was = vm_state(aws, A)
    job, ip = "", ""  # its unit, once started: this part's alone is checked (Codex round 1)
    try:  # its start too, under the clean-up (Codex round 4)
        await room_for(t, aws, running=(A,), beside=(B,))
        ip = ip_of(server, A)
        await ssh_answers(server, ip)  # EC2's `running` comes before sshd (Codex round 1)
        started = on_vm(server, ip, *JOB_START)
        assert started.ok, f"the job: exit {started.returncode}: {started.stderr.strip()[-300:]}"
        job = job_unit(started.stdout)
        before = read(server, ip)
        assert job in (before["jobs"] or ()), f"{job} doesn't run on {A}: {before['jobs']}"
        _, text = await t.run(f"!rollout {rigged.release} {A} if-idle", phrase=False)
        rows = {r["participant"]: r for r in table(text, "participant")}
        assert rows[A]["install"] == "skipped", rows[A]
        assert skipped_busy(rows[A]["failures"]), rows[A]["failures"]
        assert re.search(r"^1 VM\(s\) skipped: nothing was installed there;", text, re.M), text
        after = read(server, ip)
        assert pid_of(after, A) == pid_of(before, A), "the bridge of a busy VM was restarted"
        assert job in (after["jobs"] or ()), f"{job} ended during the rollout: {after['jobs']}"
        after_run(after, A)
    finally:
        try:  # the job stopped, and checked gone, whatever happened
            if job:  # this run's alone: a job of an earlier one is left (Codex round 2)
                on_vm(server, ip, *JOB_STOP)
                gone = lambda f: f["jobs"] is not None and job not in f["jobs"]  # noqa: E731
                await until(lambda: read(server, ip), gone,
                            what=f"{job} on {A} stopped", within=120, every=5)  # fmt: skip
        finally:  # the fleet as it was found
            if was in ("stopped", "stopping") and vm_state(aws, A) in ("pending", "running"):
                await t.run(f"!stop {A}", phrase=False)
                await wait_state(aws, A, "stopped")
