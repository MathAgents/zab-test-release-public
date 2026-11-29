"""The files host's first install (`files-host/first.py`; #1139): a host whose running release
has no update helper, taken to a release by that release's own helper, with no request. Offline,
through `test_adminserver_files_update`'s `FilesHost` and `FakeHost` (its module doc says what
they stand for), on a host of v0.2.19's layout, as that release's README installs and updates
it: `REVISION`, `src`, `venv` and `workshop/files`, no `workshop/adminserver`; its unit; and
`.old`, the release before, which its own hand update left."""

import argparse
import dataclasses
import fcntl
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys

import pytest
import upgrade_files

from workshop.test_adminserver_deploy import ROOT, _tools_missing, files_tree_of
from workshop.test_adminserver_deploy import index as index  # the fixtures
from workshop.test_adminserver_files_switch import (
    OLD_UNIT,
    _kill_switch_at,
    names,
    records,
    status,
    unit,
)
from workshop.test_adminserver_files_update import NOW, SETTINGS, refused, release, staged, upd
from workshop.test_adminserver_files_update import host as host
from zab.admin import fileshost

pytestmark = [
    pytest.mark.skipif(bool(_tools_missing()), reason=_tools_missing() or "ok"),
    pytest.mark.deploy_rig,  # root's code on the files host, under its Python 3.12 (#988)
]
SCRIPT = ROOT / "workshop/adminserver/files-host/first.py"
sys.modules.setdefault("update", upd)  # first.py's `import update`: the helper, loaded once
_SPEC = importlib.util.spec_from_file_location("files_host_first", SCRIPT)
first = importlib.util.module_from_spec(_SPEC)
sys.modules["files_host_first"] = first
_SPEC.loader.exec_module(first)

OLD_REVISION = "5" * 40
LAYOUT = ["REVISION", "src", "venv", "workshop"]
BEFORE = "[Service]\nthe release before's\n"  # .old's saved unit, of the hand update before


@pytest.fixture
def old(host):
    """`host` in v0.2.19's layout (module doc): v0.3.0 runs there, with no helper, and with no
    state directory of the helper's, which the update unit makes at its first start (#1144's
    Codex review: `FilesHost` makes one). What is left of `FilesHost`'s that such a host lacks
    is what the bootstrap's block makes before it runs first.py: the selftest's key, and
    `allowed_signers`."""
    shutil.rmtree(host.root / "var")
    (host.running / "REVISION").write_text(OLD_REVISION + "\n")
    (host.running / "venv/bin").mkdir(parents=True)
    (host.running / "workshop/files").mkdir(parents=True)
    (host.running / "workshop/files/server.py").write_text("# v0.3.0's\n")
    (host.root / "opt/zab-files.old").mkdir()
    (host.root / "opt/zab-files.old/zab-files.service.installed").write_text(BEFORE)
    return host


def tag_id(host, name: str) -> str:
    return host.rig.git("rev-parse", f"refs/tags/{name}")


def install(host, name: str = "v0.3.1", *, tag: str = "", settings=SETTINGS, paths=None) -> dict:
    """The first install of `name`, as the block asks for it: with the tag object it verified."""
    return first.first(
        paths or host.paths, host.system, settings, name, tag or tag_id(host, name), NOW
    )


def serves_the_old_release(host) -> None:
    """What ran before, as it was, with its unit (and that unit's copy, once a switch saved
    it there)."""
    assert [n for n in names(host.running) if n != "zab-files.service.installed"] == LAYOUT
    assert (host.running / "REVISION").read_text() == OLD_REVISION + "\n"
    assert (host.running / "src/zab/__init__.py").read_text() == '__version__ = "0.3.0"\n'
    assert unit(host) == OLD_UNIT and host.system.active["zab-files"]


def nothing_changed(host) -> None:
    """A refusal before the staging: no `.new`, the release before's `.old` still there, no
    unit of the staged server, nothing restarted."""
    serves_the_old_release(host)
    assert not host.staged.exists() and host.system.units == []
    assert (host.root / "opt/zab-files.old/zab-files.service.installed").read_text() == BEFORE


def test_a_host_without_the_helper_is_taken_to_the_release(old, tmp_path, monkeypatch, capsys):
    """Staged, checked and switched by the release's own helper, as an in-band update: every
    staged check, the switch, the checks after it, the first checks. What it records is what
    the admin server reads after: the release, its commit and its files_tree, so that `!version`
    says `up to date` and `!upgrade-files` of that release has nothing to change."""
    found = install(old)
    assert (found["ok"], found["phase"], found["message"]) == (True, "done", "switched and checked")
    commit, tree = old.rig.git("rev-parse", "v0.3.1^{commit}"), files_tree_of(old.rig, "v0.3.1")
    assert (found["release"], found["from"], found["commit"]) == ("v0.3.1", "v0.3.0", commit)
    helper = old.running / "workshop/adminserver/files-host"
    assert (helper / "update.py").is_file() and (helper / "first.py").is_file()
    assert (old.running / "REVISION").read_text() == commit + "\n"
    assert (old.running / "FILES_TREE").read_text() == tree + "\n"
    before = old.root / "opt/zab-files.old"  # what ran, kept for a rollback, with its unit
    assert names(before) == [*LAYOUT, "zab-files.service.installed"]
    assert (before / "zab-files.service.installed").read_text() == OLD_UNIT
    assert unit(old) == (ROOT / staged.UNIT_FILE).read_text()
    ran = [call[0] for call in old.system.calls]
    for check in ("the venv", "pip's install of requirements.txt", "the import check",
                  "the gone check's copy"):  # fmt: skip
        assert ran.count(check) == 1, check
    assert ran.count("the selftest") == 2  # the staged server's, then the switched one's
    assert ran.count("the share probe's git push") == 3  # the push check; the share, deleted
    assert len(found["first_checks"]) == 2
    said = status(old)
    runs = {"release": "v0.3.1", "commit": commit, "files_tree": tree}
    assert said == {"version": 1, "plan": "", "phase": "done", "updated": said["updated"],
                    "running": runs}  # fmt: skip
    (line,) = records(old)
    assert (line["plan"], line["phase"], line["release"], line["from"], line["files_tree"]) == (
        "", "done", "v0.3.1", "v0.3.0", tree)  # fmt: skip
    phases = [line.removeprefix(first.SAID + " ") for line in capsys.readouterr().err.splitlines()]
    assert phases == ["staging", "testing the staged release", "switching", upd.switch.CHECKED]
    # what the admin server reads of it (#1139): !version, and !upgrade-files' plan
    body = (old.root / "var/lib/zab-files-update/status/status.json").read_bytes()
    assert fileshost.line(fileshost.parse(body), tree) == (
        f"files host: zab v0.3.1+{commit[:12]} · up to date")  # fmt: skip
    opt = tmp_path / "admin"
    (opt / "releases/v0.3.1").mkdir(parents=True)
    (opt / "current").symlink_to(opt / "releases/v0.3.1")
    record = {"event": "upgrade", "version": "v0.3.1", "commit": commit, "files_tree": tree}
    (opt / "deploys.jsonl").write_text(json.dumps(record) + "\n")
    monkeypatch.setattr(upgrade_files, "_get", lambda url: (200, body))
    args = argparse.Namespace(release="v0.3.1", opt=str(opt), files_url="https://files.example.org")
    assert upgrade_files.plan(args) == upgrade_files.NOTHING


def renamed(host) -> None:
    host.rig.git("update-ref", "refs/tags/v0.3.2", tag_id(host, "v0.3.1"))


@pytest.mark.parametrize(
    ("make", "name", "text"),
    [
        (lambda h: release(h.rig, "v0.3.2", signer="light"), "v0.3.2", "a lightweight tag"),
        (lambda h: release(h.rig, "v0.3.2", signer=None), "v0.3.2", "not signed with an SSH key"),
        (lambda h: release(h.rig, "v0.3.2", signer="mallory"), "v0.3.2", "not signed by a key in"),
        (renamed, "v0.3.2", "refs/tags/v0.3.2 holds a tag object named otherwise"),
        (lambda h: release(h.rig, "v0.3.2rc1"), "v0.3.2rc1",
         'a release candidate, and update.toml has release = "final"'),
        (lambda h: release(h.rig, "v0.3.2", edit=lambda repo: h.rig.write_pyproject("9.9.9")),
         "v0.3.2", "pyproject.toml has another version"),
        (lambda h: None, "v0.3.9", "the fetch of v0.3.9 from"),
    ],
)  # fmt: skip
def test_a_tag_that_doesnt_verify_is_refused_with_nothing_changed(old, make, name, text):
    """Checks 6 and 7, the helper's own (`tagcheck.verify`), whatever the block verified
    before it: a lightweight tag, an unsigned one, another signer's, a ref renamed, another
    kind, a pyproject.toml of another version, a tag the repository lacks."""
    make(old)
    found = install(old, name, tag="1" * 40)
    refused(found, text)
    assert found["phase"] == "refused"
    nothing_changed(old)
    assert (status(old)["plan"], status(old)["phase"]) == ("", "refused")
    assert text in records(old)[-1]["message"]


def test_a_tag_other_than_the_one_the_block_verified_is_refused(old):
    """Check 8: the helper that installs is of the tag it installs. v0.3.1 verifies, signed and
    named; the block verified another object."""
    refused(install(old, tag="1" * 40), f"v0.3.1 is tag {tag_id(old, 'v0.3.1')}, not {'1' * 40}")
    nothing_changed(old)


def test_a_release_before_the_floor_is_refused(old):
    """A rollback to a release whose server doesn't name its organization would end broken."""
    (old.running / "src/zab/__init__.py").write_text('__version__ = "0.2.17"\n')
    with pytest.raises(first.Refused, match=r"v0\.2\.17 runs, a release before v0\.2\.18"):
        install(old)
    assert not old.staged.exists() and old.system.units == [] and records(old) == []


def test_a_key_that_cant_push_yet_stops_before_anything_is_tried(old, tmp_path):
    """The push check, as zab-files-selftest, with the ssh command of the selftest's own
    pushes: a scratch repository the key can't push to is NoPush, with nothing fetched, staged
    or said; one it can push to gets no ref from the check."""
    nowhere = dataclasses.replace(old.paths, push_url=str(tmp_path / "none.git"))
    with pytest.raises(first.NoPush, match="can't push to Example/zab-scratch yet: the share"):
        install(old, paths=nowhere)
    nothing_changed(old)
    assert not (old.root / "var/lib/zab-files-update/status").exists() and records(old) == []
    (push,) = [call for call in old.system.calls if call[0] == "the share probe's git push"]
    assert push[1][-4:-1] == ["--dry-run", "-q", nowhere.push_url]
    assert push[2] == staged.SELFTEST_USER and "IdentitiesOnly=yes" in push[3]["GIT_SSH_COMMAND"]
    first.push_check(old.paths, old.system, SETTINGS.scratch)
    assert old.system.git("for-each-ref") == ""  # it sent nothing


@pytest.mark.parametrize(
    ("part", "phase"),
    [
        ("start", "refused"), ("selftest", "refused"), ("gone", "refused"),
        ("recheck", "refused"),
        ("restart", "rolled back: the unit"), ("css-new", "rolled back: files.css"),
        ("rendering", "rolled back: the journal"),
        ("selftest-new", "rolled back: the selftest failed (exit 1)"),
    ],
)  # fmt: skip
def test_a_failure_leaves_the_old_release_serving_and_a_second_run_installs(old, part, phase):
    """A staged check that fails refuses, with the service untouched; a check after the switch
    that fails rolls back to the release before, which has no helper, with its unit. Either
    way the next run, once the cause is gone, installs the release."""
    old.system.fail.add(part)
    found = install(old)
    assert (found["ok"], found["phase"]) == (False, phase), found
    serves_the_old_release(old)
    assert status(old)["phase"] == phase and status(old)["running"]["release"] == "v0.3.0"
    assert (old.root / "opt/zab-files.failed").exists() is phase.startswith("rolled back")
    old.system.fail.clear()
    again = install(old)
    assert (again["ok"], again["phase"]) == (True, "done"), again
    assert status(old)["running"]["release"] == "v0.3.1"
    assert names(old.root / "opt/zab-files.old") == [*LAYOUT, "zab-files.service.installed"]
    assert not (old.root / "opt/zab-files.failed").exists()


def test_a_rollback_that_fails_is_broken(old):
    old.system.fail |= {"selftest-new", "rollback"}
    found = install(old)
    assert (found["ok"], found["phase"]) == (False, "broken"), found
    with pytest.raises(first.Refused, match="the release put back didn't restart"):
        install(old)  # the next run's recovery, still broken: nothing more is tried


@pytest.mark.parametrize(
    ("cut", "said"),
    [
        ("marker", "a switch cut before its renames changed nothing"),
        ("first rename", "a switch cut between its renames was undone"),
        ("second rename", "a switch cut before its checks passed was rolled back"),
        ("restart", "a switch cut before its checks passed was rolled back"),
        ("checked", "a switch cut before its checks passed was rolled back"),
    ],
)
def test_a_first_install_cut_at_its_switch_is_put_right_by_the_next(
    old, monkeypatch, capsys, cut, said
):
    """The helper killed at each step of its switch: the release put back has no helper, so
    the next first install recovers, from its own copy, under the lock, before anything else;
    then it installs."""
    _kill_switch_at(cut, old, monkeypatch)
    with pytest.raises(SystemExit):
        install(old)
    monkeypatch.undo()
    real = first.push_check

    def recovered_first(*args):  # what the recovery left, before anything else is tried
        serves_the_old_release(old)
        assert status(old)["phase"] == "rolled back: cut"
        real(*args)

    monkeypatch.setattr(first, "push_check", recovered_first)
    capsys.readouterr()
    again = install(old)
    assert f"zab-files-update: no plan: {said}" in capsys.readouterr().err
    assert (again["ok"], again["phase"]) == (True, "done"), again
    assert [line["phase"] for line in records(old)] == ["rolled back: cut", "done"]
    assert status(old)["running"]["release"] == "v0.3.1"
    state = old.root / "var/lib/zab-files-update"
    assert not (state / "switch-pending").exists() and not (state / "rollback-pending").exists()


def test_a_first_install_cut_in_its_first_checks_wait_runs_already(old, monkeypatch):
    """Switched and checked, then killed in the 5½ minutes' wait: the next run says so, and
    changes nothing."""

    def sleep(seconds):
        raise SystemExit("killed in the wait")

    monkeypatch.setattr(old.system, "sleep", sleep)
    with pytest.raises(SystemExit):
        install(old)
    monkeypatch.undo()
    restarts = old.system.restarts
    assert install(old) == {"ok": True, "message": "v0.3.1 runs already"}
    assert status(old)["phase"] == "done" and old.system.restarts == restarts


@pytest.mark.parametrize("how", ["no helper", "another commit", "no FILES_TREE", "its helper gone"])
def test_the_releases_version_run_otherwise_than_as_installed_is_refused(old, how):
    """#1144's Codex review: `runs already` is said of the release as its helper installs it
    alone: the helper there, `REVISION` and `FILES_TREE` the verified tag's. Its version
    staged by hand, without the helper or from another commit, is refused, with nothing
    changed: never taken for installed."""
    if how == "no helper":  # the release's files alone, staged over a host of the old layout
        (old.running / "src/zab/__init__.py").write_text('__version__ = "0.3.1"\n')
    else:
        assert install(old)["phase"] == "done"
        if how == "another commit":
            (old.running / "REVISION").write_text("6" * 40 + "\n")
        elif how == "no FILES_TREE":
            (old.running / "FILES_TREE").unlink()
        else:
            (old.running / first.HELPER).unlink()
    units, restarts = list(old.system.units), old.system.restarts
    with pytest.raises(first.Refused, match=r"v0\.3\.1 runs here, but not as its helper installs"):
        install(old)
    assert (old.system.units, old.system.restarts) == (units, restarts) and not old.staged.exists()


def test_the_release_as_installed_is_held_to_the_blocks_tag_too(old):
    """`runs already` after the same checks as an install: the tag fetched and verified, and
    the object the block verified (check 8)."""
    assert install(old)["phase"] == "done"
    assert install(old) == {"ok": True, "message": "v0.3.1 runs already"}
    with pytest.raises(first.Refused, match=f"v0.3.1 is tag .*, not {'1' * 40}"):
        install(old, tag="1" * 40)


def test_a_healthy_service_whose_start_the_journal_dropped_runs_already(old):
    """#1144's Codex review, round 5: a switch reads the journal's line of the service's start
    just after it restarted it. A paste long after finds a service that is active and answers
    `files.css`, and whose start journald has dropped: it is asked as it is now, and never
    told to restart a healthy files host."""
    assert install(old)["phase"] == "done"
    old.system.invoked["zab-files"] = len(old.system.lines)  # its start, gone from the journal
    assert old.system.journal("zab-files") == [] and old.system.active["zab-files"]
    restarts = old.system.restarts
    assert install(old) == {"ok": True, "message": "v0.3.1 runs already"}
    assert old.system.restarts == restarts


def test_the_release_in_place_whose_service_is_down_doesnt_run_already(old, tmp_path):
    """#1144's Codex review, round 4: the records on disk are no proof that the release works.
    After a boot at which zab-files failed to start, `REVISION`, `FILES_TREE` and the helper
    are as an install left them: `runs already` would send the bootstrap on with the host
    down. The service is asked, by a switch's own checks, and so is the key, by the push
    check, each time."""
    assert install(old)["phase"] == "done"
    old.system.active["zab-files"] = False  # a boot since, at which it didn't start
    restarts = old.system.restarts
    said = r"v0\.3\.1 is installed here, but zab-files doesn't pass its checks \(the unit: not"
    with pytest.raises(first.Refused, match=said) as caught:
        install(old)
    assert "sudo systemctl restart zab-files" in str(caught.value)  # what to do, then paste
    assert old.system.restarts == restarts and not old.staged.exists()  # nothing changed
    old.system.active["zab-files"] = True
    nowhere = dataclasses.replace(old.paths, push_url=str(tmp_path / "nowhere"))
    with pytest.raises(first.NoPush):  # its key, off the scratch repository since
        install(old, paths=nowhere)
    assert install(old) == {"ok": True, "message": "v0.3.1 runs already"}


def test_no_ref_the_repository_holds_fails_the_push_check(old):
    """#1144's Codex review: the dry run's ref is named by the probe commit, new each time. A
    ref of a fixed name, there at another commit, would have git refuse the push as no
    fast-forward, whatever the key: `NoPush`, at every paste."""
    bare = old.paths.push_url
    empty = old.rig.run("git", "-C", bare, "hash-object", "-t", "tree", "-w", "/dev/null")
    there = old.rig.run("git", "-C", bare, "commit-tree", empty.stdout.strip(), "-m", "another")
    for name in ("probe-0", "probe-1"):
        ref = f"refs/zab/shares/{name}"
        old.rig.run("git", "-C", bare, "update-ref", ref, there.stdout.strip(), check=True)
    first.push_check(old.paths, old.system, SETTINGS.scratch)
    (push,) = [call for call in old.system.calls if call[0] == "the share probe's git push"]
    sha, _, ref = push[1][-1].partition(":")
    assert ref == f"refs/zab/shares/probe-{sha}" and len(sha) == 40


def test_one_run_at_a_time(old):
    """Under the helper's own lock: a run of the timer's, or another paste, is never joined."""
    (old.root / "var/lib/zab-files-update").mkdir(parents=True)
    with open(old.root / "var/lib/zab-files-update/lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        with pytest.raises(first.Refused, match="another run of the helper holds its lock"):
            install(old)
    nothing_changed(old)


def run_main(old, monkeypatch, fail=frozenset(), *, name="v0.3.1", gone=False) -> int:
    """`first.main` as the block runs it, on `old`. `nopush` in `fail`: a scratch repository
    the key can't push to. `gone`: a terminal that went away, every write to it an error."""
    paths = old.paths
    if "nopush" in fail:
        paths = dataclasses.replace(paths, push_url=f"{old.root}/none.git")
    old.system.fail |= set(fail) - {"nopush"}
    (old.root / "etc/zab-files/update.toml").write_text(
        'host = "files.example.org"\nrelease = "final"\nrepo = "https://github.com/Example/zab.git"'
        '\nrequest = "https://admin.example.org/_zab/files-host/request.json"\n'
        'scratch = "zab-scratch"\n'
    )
    monkeypatch.setattr(first, "Paths", lambda: paths)
    monkeypatch.setattr(first, "System", lambda paths: old.system)
    real = os.write

    def write(fd, data):
        if fd == 2 and gone:
            raise OSError(5, "Input/output error")
        return real(fd, data)

    monkeypatch.setattr(first.os, "write", write)
    umask = os.umask(0o022)
    try:
        code = first.main([name, tag_id(old, name)])
        assert os.umask(umask) == 0o077  # the update unit's, for what it writes
    finally:
        os.umask(umask)
    return code


#: What breaks, `main`'s exit, its last line's start, and the phase the status then says.
EXITS = [
    (set(), 0, "switched and checked", "done"),
    ({"selftest"}, 1, "the selftest failed (exit 1)", "refused"),
    ({"selftest-new"}, 1, "rolled back: the selftest", "rolled back: the selftest failed (exit 1)"),
    ({"nopush"}, first.NO_PUSH, "the selftest's key can't push to Example/zab-scratch yet", ""),
]


@pytest.mark.parametrize(("fail", "code", "said", "phase"), EXITS)
@pytest.mark.parametrize("gone", [False, True])
def test_the_exit_says_what_the_block_does_next(
    old, monkeypatch, capfd, fail, code, said, phase, gone
):
    """0: the release runs; NO_PUSH: the block prints the key and stops; 1: it stops. With the
    terminal gone (#1144's Codex review), every line being best effort (a phase's, the last
    one, the first checks', the helper's own), the exit is the same, and so are what is
    installed and what the status says."""

    def handler(signum, frame):  # a handler of this test's own: pytest's may be any, as
        pass  # under nohup, which starts it with the hangup ignored (Codex, round 3)

    inherited = signal.signal(signal.SIGHUP, handler)
    try:
        assert run_main(old, monkeypatch, fail, gone=gone) == code
        assert signal.getsignal(signal.SIGHUP) is handler  # put back as it was
    finally:
        signal.signal(signal.SIGHUP, inherited if inherited is not None else signal.SIG_DFL)
    lines = capfd.readouterr().err.splitlines()
    if gone:
        assert lines == []
    else:
        assert lines[-1 if code else -3].startswith(f"{first.SAID} {said}")
    assert not isinstance(sys.stderr, first._Stderr)  # the one before, put back too
    state = old.root / "var/lib/zab-files-update"  # made by first.py, under the unit's umask
    assert state.stat().st_mode & 0o7777 == 0o711
    if phase:
        assert status(old)["phase"] == phase
        assert status(old)["running"]["release"] == ("v0.3.0" if code else "v0.3.1")
    else:
        assert not (old.root / "var/lib/zab-files-update/status").exists()


CHILD = """import importlib.util, sys
spec = importlib.util.spec_from_file_location("first", sys.argv[1])
first = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first)
case = sys.argv[2]
def stub(*args):
    if case == "nopush":
        raise first.NoPush("the selftest's key can't push yet")
    if case == "refused":
        raise first.Refused("refused before anything was tried")
    return {"ok": case == "done", "message": case, "first_checks": ["gone check", "share check"]}
first.first, first.update.settings = stub, lambda paths: None
sys.exit(first.main(["v0.3.1", "1" * 40]))
"""


@pytest.mark.parametrize(
    ("case", "code"), [("done", 0), ("rolled back", 1), ("refused", 1), ("nopush", first.NO_PUSH)]
)
def test_the_process_exits_as_main_says_whatever_became_of_stderr(case, code):
    """#1144's Codex review, as the block reads it: the process's own exit status, with stderr
    a pipe that nobody reads any more. A stream that kept a line it couldn't write would fail
    Python's flush at exit, which ends 120. With one that works, the same status."""
    argv = [sys.executable, "-I", "-B", "-c", CHILD, str(SCRIPT), case]
    read, write = os.pipe()
    os.close(read)
    try:
        gone = subprocess.run(argv, stderr=write, check=False, timeout=60)  # noqa: S603
    finally:
        os.close(write)
    there = subprocess.run(argv, stderr=subprocess.PIPE, text=True, check=False, timeout=60)  # noqa: S603
    assert (gone.returncode, there.returncode) == (code, code)
    assert there.stderr.splitlines()[0].startswith(f"{first.SAID} ")


#: first.py in a session of its own, its terminal a pty: once its install is under way, the
#: terminal goes away (the pty's other end is closed), as when an SSH session is lost. Prints
#: how first.py ended. argv: first.py, a file the install writes at its end, the install.
LOST_SESSION = """import os, pty, signal, sys
pid, terminal = pty.fork()
if pid == 0:
    signal.signal(signal.SIGHUP, signal.SIG_DFL)  # as a login starts it, whatever pytest inherited
    os.execv(sys.executable, [sys.executable, "-I", "-B", "-c", sys.argv[3], *sys.argv[1:3]])
said = b""
while b"installing" not in said:
    said += os.read(terminal, 1024)
os.close(terminal)
print(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))
"""
#: The install, a stand-in: it says it is under way, waits for its terminal to go (a write to
#: it fails), runs a command that the hangup reaches too, and ends.
INSTALL = """import importlib.util, os, subprocess, sys, time
spec = importlib.util.spec_from_file_location("first", sys.argv[1])
first = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first)
def stub(*args):
    print("installing", file=sys.stderr, flush=True)
    for _ in range(1000):
        try:
            os.write(2, b".")
        except OSError:
            break
        time.sleep(0.01)
    command = 'kill -HUP $$; echo "a command of the install went on" >"$0"'
    subprocess.run(["/bin/sh", "-c", command, sys.argv[2] + ".command"], check=True)
    with open(sys.argv[2], "w") as f:
        f.write("the install went on to its end\\n")
    return {"ok": True, "message": "switched and checked"}
first.first, first.update.settings = stub, lambda paths: None
sys.exit(first.main(["v0.3.1", "1" * 40]))
"""


def test_a_lost_session_ends_no_install(tmp_path):
    """#1144's Codex review, round 2: closing the terminal sends its processes a hangup, which
    ended first.py where it stood: at its switch, with the recovery left for the next login.
    It ignores the hangup from before the install, and so does every command it runs: the
    install goes on to its end, and exits as it would have."""
    end = tmp_path / "end"
    argv = [sys.executable, "-I", "-B", "-c", LOST_SESSION, str(SCRIPT), str(end), INSTALL]
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)  # noqa: S603
    assert (done.stdout.strip(), done.stderr) == ("0", ""), done.stdout + done.stderr
    assert end.read_text() == "the install went on to its end\n"
    assert (tmp_path / "end.command").read_text() == "a command of the install went on\n"


def test_a_same_version_whose_tag_doesnt_verify_exits_1(old, monkeypatch, capfd):
    """A tag refusal before anything is tried (`as_installed`'s) is said, and exits 1."""
    release(old.rig, "v0.3.2", signer="light")
    (old.running / "src/zab/__init__.py").write_text('__version__ = "0.3.2"\n')
    assert run_main(old, monkeypatch, name="v0.3.2") == 1
    assert (
        capfd.readouterr().err
        == f"{first.SAID} v0.3.2: a lightweight tag, which has no signature\n"
    )


@pytest.mark.parametrize("argv", [["v0.3.1"], ["0.3.1", "1" * 40], ["v0.3.1", "refs/tags/x"]])
def test_the_arguments_are_a_release_and_a_tag_objects_id(argv):
    with pytest.raises(SystemExit) as caught:
        first.main(argv)
    assert caught.value.code == 2


def test_it_runs_on_the_system_python_with_the_tag_checks_alone():
    """As the block runs it: the system python3 -I -B -S on a copy of the release's helper,
    which imports the standard library, its siblings and `zab.admin.tagcheck` alone."""
    from admin.test_admin_imports import HELPER_PROBE, TAGCHECK_IMPORTS

    code = f"import runpy; runpy.run_path({str(SCRIPT)!r}, run_name='__main__')"
    argv = ["/usr/bin/python3", "-I", "-B", "-S", "-c", HELPER_PROBE, code, "--help"]
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)  # noqa: S603
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("usage: zab-files-first-install")
    report = json.loads(done.stdout.splitlines()[-1])
    ours = {name: file for name, file in report["modules"].items() if name.split(".")[0] == "zab"}
    assert set(ours) == TAGCHECK_IMPORTS
    siblings = {"host", "staged", "switch", "update"}
    assert all(report["modules"][name].startswith(str(SCRIPT.parent)) for name in siblings)
    others = {name.split(".")[0] for name in report["modules"]} - {"zab", "__main__", *siblings}
    assert others <= set(report["names"]), others - set(report["names"])
