"""A26's reading of the bots' words (#998), offline: the growth's line the scenario waits for
is the one `autogrow.alert` writes, and the size it expects is `grow_disk.py --auto-cap`'s
step. The review of #1045's notes: the topic, the 6 hours as the script names them, the marks
the no-restart check compares, the skip before any VM starts, and the console's sizes."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

from e2e.admin import test_scenarios_4_grow_disk_auto as auto
from e2e.admin import test_scenarios_8_console as console
from e2e.admin.harness.rig import E2E
from e2e.harness.vm import Result
from zab.admin import autogrow, collector, pages
from zab.admin.costs import GP3_GB_MONTH, History

WORKSHOP = Path(__file__).resolve().parents[3] / "workshop"
if str(WORKSHOP / "aws") not in sys.path:
    sys.path.insert(0, str(WORKSHOP / "aws"))

import grow_disk  # noqa: E402


def grown(**fields):
    r = {"outcome": "grown", "instance": "i-0abc", "from": 80, "to": 120, "fs": "grown",
         "used": 58, "again": None, "reason": ""} | fields  # fmt: skip
    return autogrow.alert(auto.B, 90.0, 1794700000.0, r, autogrow.Vm())


def test_the_growths_line_is_the_bots():
    found = auto.GREW.match(grown())
    assert found, grown()
    assert found.groups() == ("80", "120", "90", "58", f"{40 * GP3_GB_MONTH:,.2f}")
    assert auto.GREW.match(grown(**{"from": 100, "to": 150, "used": 61}))
    # Not the online growth: still above the threshold, the VM stopped meanwhile, or the file
    # system alone. Each is a failure of A26, which names the line.
    assert auto.GREW.match(grown(used=88)) is None
    assert auto.GREW.match(grown(fs="next boot")) is None
    assert auto.GREW.match(grown(**{"from": 120})) is None


@pytest.mark.parametrize(("size", "step"), [(80, 120), (100, 150), (81, 122), (300, 400)])
def test_the_expected_size_is_the_scripts_step(size, step):
    """Half again, rounded up to whole GB, at most `CAP_GB`, as `grow_disk.py --auto-cap`."""
    assert auto.grown_size(size) == step


def test_the_topic_and_the_six_hours_are_the_specs():
    """N6: ADMIN §3.4's topic, a literal in A26, is the bots'; so are EBS's 6 hours."""
    assert auto.TOPIC == autogrow.TOPIC == "disk"
    assert auto.EBS_EVERY.total_seconds() == autogrow.EVERY == grow_disk.MODIFY_EVERY_S
    assert auto.SNAPSHOT == str(collector.Paths().console / "snapshot.json")
    assert auto.STATE == str(collector.Paths().own / "state.json")


class Ec2:
    """`grow_disk.py`'s EC2 for zab-test-b, its volume grown to 120 GB at `started`."""

    def __init__(self, started: dt.datetime) -> None:
        self.started = started

    def find_instances(self, tags, states):
        tagged = [{"Key": k, "Value": v} for k, v in tags.items()]
        root = {"DeviceName": "/dev/sda1", "Ebs": {"VolumeId": "vol-0def"}}
        return [{"InstanceId": "i-0abc", "State": {"Name": "running"},
                 "PublicIpAddress": "198.51.100.2", "RootDeviceName": "/dev/sda1",
                 "BlockDeviceMappings": [root], "Tags": tagged}]  # fmt: skip

    def volumes(self, ids):
        return [{"VolumeId": "vol-0def", "Size": 120, "VolumeType": "gp3",
                 "Attachments": [{"InstanceId": "i-0abc"}],
                 "Tags": [{"Key": "workshop", "Value": "zab-admin-e2e"}]}]  # fmt: skip

    def volume_modifications(self, vid):
        return [{"StartTime": self.started, "ModificationState": "optimizing"}]


@pytest.mark.parametrize("minute", [0, 59])
def test_the_refusal_names_the_modifications_start_plus_six_hours(minute):
    """N1: `!grow-disk` within the 6 hours names when EBS allows the next, as A26 expects it
    from EC2's start time: to the minute, whatever the seconds, and on the next day here."""
    started = dt.datetime(2026, 11, 14, 21, minute, 47, tzinfo=dt.UTC)
    out: list[str] = []
    rows = [{"slug": auto.B, "ip": "198.51.100.2"}]
    code = grow_disk.run(rows, Ec2(started), slug=auto.B, size=122, dry_run=True, log=out.append,
                         scope={"workshop": "zab-admin-e2e"},
                         now=lambda: started + dt.timedelta(minutes=5))  # fmt: skip
    assert code == 1 and auto.again_from(started) in out[0], out
    assert auto.again_from(started).endswith(f"2026-11-15 03:{minute:02d} UTC")
    other = started + dt.timedelta(minutes=1)
    assert auto.again_from(other) not in out[0]


class Vm:
    """The server, as A26's `on_vm` reaches zab-test-b: `MARKS`'s output."""

    def __init__(self, stdout: str, code: int = 0) -> None:
        self.stdout, self.code = stdout, code

    def as_admin(self, *argv, timeout=300, input=None):
        assert auto.MARKS in argv
        return Result(self.code, self.stdout, "")


WHOLE = "0b3c\n5021.47\nMainPID=4242\nNRestarts=0\nActiveState=active\n"


@pytest.mark.parametrize(
    ("stdout", "known"),
    [
        (WHOLE, True),
        (WHOLE.replace("MainPID=4242", "MainPID=0"), False),  # a unit with no process
        (WHOLE.replace("NRestarts=0\n", ""), False),  # a property left out
        (WHOLE.replace("MainPID=4242\n", ""), False),
        (WHOLE.replace("active", "activating"), False),
        (WHOLE.replace("5021.47", ""), False),
        ("", False),  # no answer: {}
    ],
)
def test_the_no_restart_check_compares_known_marks(stdout, known):
    """N7: the marks before the growth have everything compared after it, so that two missing
    values never compare equal."""
    found = auto.marks(Vm(stdout), "198.51.100.2")
    assert auto.bridge_known(found) is known, found
    assert auto.bridge_known(auto.marks(Vm(WHOLE, code=255), "198.51.100.2")) is False


class Aws:
    """EC2 as the rig reads it: zab-test-b's volume's modifications."""

    def __init__(self, started: dt.datetime | None) -> None:
        self.aws, self.started = self, started

    def ec2(self, op, **kw):
        assert op == "describe_volumes_modifications", op
        assert kw == {"Filters": [{"Name": "volume-id", "Values": ["vol-0def"]}]}, kw
        found = [{"StartTime": self.started, "ModificationState": "completed", "TargetSize": 120}]
        return {"VolumesModifications": found if self.started else []}


class Started(Exception):
    """`room_for` reached: the part would start or stop VMs."""


@pytest.mark.parametrize("hours", [1, 7, None])
async def test_a26_skips_before_it_starts_or_stops_any_vm(monkeypatch, hours):
    """N4: within EBS's 6 hours of the volume's last change, the part skips, naming the time,
    before `room_for` may start zab-test-b; past them, or never changed, it goes on to it."""
    now = dt.datetime.now(dt.UTC)
    aws = Aws(None if hours is None else now - dt.timedelta(hours=hours))
    monkeypatch.setattr(auto, "talk", lambda *args: "talk")
    monkeypatch.setattr(auto, "volume_of", lambda rig, slug: {"VolumeId": "vol-0def", "Size": 80})

    async def room_for(t, rig, **kw):
        raise Started(kw)

    monkeypatch.setattr(auto, "room_for", room_for)
    run = auto.test_a26_a_filling_disk_grows_by_itself_online.__wrapped__  # not `requires`'
    expected = pytest.skip.Exception if hours == 1 else Started
    with pytest.raises(expected) as stopped:
        await run(None, None, None, None, None, aws, "n")
    if hours == 1:
        allowed = aws.started + auto.EBS_EVERY
        assert f"next growth from {allowed:%H:%M} UTC" in str(stopped.value)
        assert "--scenarios go,A26" in str(stopped.value)


class Files:
    """The server's files, as A26 reads them as root: the collector's state and snapshot."""

    def __init__(self, state: str = "", snapshot: str = "") -> None:
        self.files = {auto.STATE: state, auto.SNAPSHOT: snapshot}

    def read(self, path: str) -> str:
        return self.files[path]


T0 = 1.8e9  # the VM's creation and launch


def seen(*sizes: tuple[float, int]) -> History:
    """zab-test-b's cost history after the collector's passes at these times, each reading the
    volume at that size."""
    history, vm = History(), {"type": "t3.medium", "state": "running", "launched": T0,
                              "created": T0}  # fmt: skip
    for at, gb in sizes:
        history.observe("i-0abc", E2E.name, auto.B, vm | {"volume_gb": gb}, at)
    return history


def test_the_growth_is_timed_by_the_pass_that_took_it():
    """N8, Codex rounds 1 and 2: the history's change from the launched size to the grown one,
    at the time of the pass that read it. A first size is backdated to the VM's creation, so a
    history whose first read is already the grown size times nothing (Codex's reproduction)."""
    history = seen((T0 + 60, 80), (T0 + 900, 120))
    files = Files(json.dumps({"history": history.to_json(), "status": {}}))
    entry = auto.history_of(files, "i-0abc")
    assert auto.grew_at(entry, 80, 120) == T0 + 900 and history.seen["i-0abc"].volume_gb == 120
    assert auto.grew_at(entry, 100, 120) is None and auto.grew_at(entry, 80, 150) is None
    late = seen((T0 + 3000, 120)).to_json()["i-0abc"]
    assert late["volumes"] == [[T0, 120]] and auto.grew_at(late, 80, 120) is None
    assert auto.history_of(files, "i-9") == {} and auto.history_of(Files(), "i-0abc") == {}


def test_the_published_estimate_is_the_grown_sizes():
    """N8, Codex round 2: the snapshot's VM and its history from one pass (the history's `last`
    is the snapshot's `at`); the estimate as the collector publishes it (`_workshop`), at the
    grown size, above the launched size's. Reads that met two passes are none."""
    at = T0 + 4 * 86400
    history = seen((T0 + 60, 80), (T0 + 900, 120), (at, 120))
    published = history.seen["i-0abc"].cost(at, True, "us-east-1").to_json()
    vm = {"slug": auto.B, "instance": "i-0abc", "cost": published}
    snapshot = {"at": at, "workshops": {E2E.name: {"region": "us-east-1", "vms": [vm]}}}
    state = json.dumps({"history": history.to_json(), "status": {}})
    found, entry = auto.one_pass(Files(state, json.dumps(snapshot)), "i-0abc")
    assert (found["at"], found["region"], found["cost"]) == (at, "us-east-1", published)
    assert auto.estimate(entry, at, "us-east-1") == published
    assert auto.estimate(entry, at, "us-east-1", 80)["projected"] < published["projected"]
    assert auto.one_pass(Files(state, json.dumps(snapshot | {"at": at - 60})), "i-0abc") is None
    # Codex round 3: a region outside `costs.REGIONS` publishes no dollars, and A26 compares
    # the rest (its hours) alone
    unpriced = history.seen["i-0abc"].cost(at, True, "eu-west-1").to_json()
    assert unpriced["projected"] is None and auto.estimate(entry, at, "eu-west-1") == unpriced


GOLDEN = Path(__file__).resolve().parents[2] / "admin" / "golden" / "collector-snapshot.json"
NOW = 1_800_000_000.0 + 120


def snapshot_of(size_kib: int) -> dict:
    """The golden snapshot as zab-admin-e2e's, its first VM zab-test-b, read at 87% of a root
    of `size_kib` (df's 1024-blocks)."""
    found = json.loads(GOLDEN.read_text())
    section = found["workshops"][E2E.name] = found["workshops"].pop("harvard-2026")
    vm = section["vms"][0]
    vm["slug"], vm["status"]["disk_percent"] = auto.B, 87
    used = int(size_kib * 0.87)
    vm["status"]["disk"] = {"size_bytes": size_kib * 1024, "used_bytes": used * 1024,
                            "available_bytes": (size_kib - used) * 1024}  # fmt: skip
    return found


async def test_the_console_serves_the_grown_size_in_zab_test_bs_row(monkeypatch):
    """N8, Codex round 1: the label A26 checks is the one the served page has in zab-test-b's
    own row, as the snapshot it was rendered from gives it; a page that shows another size
    there fails."""
    snap, served = snapshot_of(123_729_920), {}  # df's 1024-blocks of a grown 120 GiB root

    def ask(server, method, path, *, cookie=""):
        section = served.get("snap", snap)["workshops"][E2E.name]
        if path == f"/w/{E2E.name}/":
            return 200, {}, pages.workshop(E2E.name, section, [], NOW, user="Drew")
        return 200, {}, pages.vm(E2E.name, section, auto.B, NOW, user="Drew")

    async def link_by_dm(user, bot, after):
        return "f" * 64

    class Talk:
        async def say(self, text):
            assert text == "!console"
            return 7

        async def reply(self, sent, pattern):
            return {}

    class Server:
        def read(self, path):
            assert path == console.SNAPSHOT, path
            return json.dumps(snap)

    monkeypatch.setattr(console, "ask", ask)
    monkeypatch.setattr(console, "link_by_dm", link_by_dm)
    monkeypatch.setattr(console, "sign_in", lambda server, token: "c=1")
    assert await auto.console_disk(Talk(), None, Server(), 21) == "103 of 118 GB (87%)"
    served["snap"] = snapshot_of(83_000_000)  # the page shows the size before the growth
    with pytest.raises(AssertionError, match="Disk column on the console"):
        await auto.console_disk(Talk(), None, Server(), 21)
