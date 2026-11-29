"""The first install (#1139): this release, installed by its own helper on a files host whose
running release has none, at the one-time bootstrap (workshop/files/README.md, *The in-band
update's bootstrap (once)*). After it, the host updates as `update.py`'s module doc says.

The bootstrap's block runs it as root, in the deployer's SSH session:
`/usr/bin/python3 -I -B -S <copy>/workshop/adminserver/files-host/first.py vX.Y.Z <tag>`, from
a copy of this directory, the tag checks and GitHub's host keys, which the block took from the
release's tag once it had fetched that tag and verified its signature itself, with git, against
its own `ALLOWED`. `<tag>` is the ID of the tag object it verified. The host has no request to
take, so the deployer names the release, and nothing is read from the admin server, which
need not answer yet, nor know this host. Otherwise this is `update.install`, an in-band
update's own:

- **Checks 1 to 4** (`update.py`'s module doc) are the request's: none here.
- **Checks 5 to 7**, as for a request: `update.toml`'s `release` pattern; newer than the running
  release, which its `src/zab/__init__.py` names; this helper's own anonymous fetch of that one
  tag; `tagcheck.verify` against `/etc/zab-files/allowed_signers`.
- **Check 8:** the tag verified here is the object the block verified, so that the helper that
  installs is the release it installs. Its commit and `files_tree` are that tag's, recorded as
  an in-band update records them (`REVISION`, `FILES_TREE`, the status).
- **Then** the staging, every staged check (Helper II), the switch, the checks after it and the
  rollback by itself (Helper III), with the status, under plan `""`, and a line of the record.

Under the helper's lock, and after its recovery (`update.settle`): a first install cut at its
switch is put right by the next one, from its own copy, since the release put back has no
helper to do it. A run that finds the release in place already, as this helper installs it,
its service passing its checks and its key pushing (`as_installed`), says so, and changes
nothing.

**Asked first,** which an in-band update needn't ask:
- the running release is `FLOOR` or later;
- the selftest's key pushes to the scratch repository (`push_check`): the bootstrap has just
  made that key, and the deployer adds it on GitHub.

`first.py --floor /opt/zab-files` asks the first of these alone, of this very code, and
changes nothing: the block runs it as `ubuntu`, from a copy in a temporary directory, before
its own first change (#1146).

It runs outside the update unit's sandbox, with that unit's umask; its probe's directory is in
the host's own `/tmp` (`staged.probing`), 0700, made root's by mkdtemp and then given to
`zab-files-selftest`, where the unit's is in a private one, which goes with the unit: a run
that is killed leaves a `/tmp/zab-files-probe-*` behind. Its exit: 0, the release runs;
`NO_PUSH`, the key can't push yet, and nothing was tried; 1, refused, rolled back or broken,
as its last line says (after a broken end, `BROKEN` says where the repair is).

**What the unit's limits keep from the staged checks, and a first install doesn't** (#1148).
The import check is the staged release's own code as `zab-files`: here it can write that
user's live store and cache (`/var/lib/zab-files`, `/var/cache/zab-files`) and reach the
running service's copy of its token (`/run/credentials`), all of which the unit hides. The
selftest is the staged release's as `zab-files-selftest`: here it can write its own key's
directory under `/etc/zab-files`, which the unit mounts read-only. Neither does, as released:
the first imports the server and renders one line, the second works in a temporary directory
and pushes to the scratch repository. The staged server runs in its own unit either way. And
the code is the release whose signed tag was verified twice, which runs with the service's
rights after the switch; in one attended run per host.

**A terminal that went away** changes neither the outcome nor the exit (`_Stderr`), and ends
nothing: the hangup is ignored and blocked here (`main`), so that an install whose SSH session
was lost goes on to its end by itself, switched and checked, or rolled back. The next paste
finds it at work (the helper's lock), or done. What that covers of the commands an install
runs, as seen with Ubuntu 24.04's dash, git and ssh:
- a command started by its argv inherits both, and the mask holds whatever handler it sets for
  itself. Every command of the helper's own is started so, from an argument list and never
  through a shell (`System.run`, `tagcheck.git`). Among them: git, which at a hangup would
  otherwise drop its lock files, go on, and fail; the venv and pip; systemctl and journalctl;
  ssh-keygen; the selftest, whose `/bin/sh` execs its python;
- what git starts by its argv inherits the mask (the fetch's remote helper, over HTTPS);
- a shell clears the mask of what it forks, and keeps the ignore. The install's one such
  command is the ssh of its pushes, which git hands to `sh -c` (`GIT_SSH_COMMAND`): ignored
  there, not blocked, and ssh keeps an ignore it inherits: with the hangup as `main` sets it,
  a push held open to an sshd lands across a hangup sent to its whole process group, where
  with the hangup blocked and not ignored its ssh dies (#1144).
**Not covered, should one be added:** a command run through a shell that sets its own handler,
a git hook (root's repository has none: `--template=`), a fetch over ssh (git gives its
children the default once it has set its own handler, and the shell clears the mask).

An interrupt is another matter: Ctrl-C, or a kill, at the switch is a cut, which nothing puts
right before the next paste, since the host has no timer yet.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import os
import signal
import sys
from typing import Any

sys.path.append(os.path.dirname(os.path.realpath(__file__)))  # -I: the siblings, by this path
import staged
import switch
import update  # which puts this release's src/ on the path, for the tag checks
from host import Paths, Refused, System

from zab.admin import tagcheck

#: The first release whose server says the organization it serves (#693). A rollback checks the
#: release it put back by that line (`switch.check_service`), so one to an earlier release
#: would end `broken` with that release serving.
FLOOR = "v0.2.18"
NO_PUSH = 3
SAID = "zab-files-update: first install:"
#: Said after a `broken` end, this run's or one before's that the recovery couldn't mend: the
#: release before may not be serving. The helper's next run puts right what it can (a switch
#: stopped at a rename; a rollback that didn't start, or didn't end, which gets three tries in
#: all), so a paste again comes first, with no promise of what it mends. The README says what
#: is then repaired by hand, in which exact state, and what is left alone (#1146).
BROKEN = (
    "broken: zab-files may not be serving. Paste again: the helper puts right what it can at "
    "its next run. For what it can't, and before any repair by hand: workshop/files/README.md, "
    "The in-band update's bootstrap, `broken`"
)
#: The helper, in a release that has one: part of what "runs already" asks (`as_installed`).
HELPER = "workshop/adminserver/files-host/update.py"


#: What ssh says when GitHub refuses the key itself: seen in a live trial for a key GitHub
#: doesn't know (docs/DECISIONS.md, the verification log, 2026-11-29), and the one refusal
#: `NoPush` is for. A deploy key without write access wasn't tried, and GitHub's documentation
#: gives no text for it: it is an ordinary refusal here, with git's own words in its line.
KEY_REFUSED = "Permission denied (publickey)"


class NoPush(Refused):
    """The selftest's key can't push to the scratch repository yet: nothing was tried."""


class _Stderr:
    """The deployer's terminal for a whole run, best effort and unbuffered: this file's lines,
    the helper's own (`update.settle`) and argparse's. A terminal that went away changes no
    outcome, and no exit status: a stream that kept what it couldn't write would fail Python's
    flush at exit, which then ends 120 whatever `main` returned (#1144's Codex review).

    By a descriptor of its own, a copy of 2 taken at the start, never the number 2: started
    with no stderr at all (`2>&-`), the next file this run opens takes that number, the
    helper's lock, and the lines would be written into it (the fresh review of #1144, N6)."""

    def __init__(self) -> None:
        try:
            self.fd = os.dup(2)
        except OSError:  # no stderr to write to: nothing is written
            self.fd = -1

    def write(self, text: str) -> int:
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                os.write(self.fd, text.encode("utf-8", "replace"))
        return len(text)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self.fd)
            self.fd = -1


def key_loads(paths: Paths, system: System) -> None:
    """The selftest's user loads its own key, with no prompt: asked before a refusal is laid
    to GitHub. An ssh that can't load the key (its mode, its owner, a passphrase, a file that
    is no key) offers none, and ends with the same `Permission denied (publickey)` as for a key
    GitHub doesn't know: the fault is this host's then, and the key GitHub holds may be the
    right one (#1144's Codex review, round 7). Refused, with ssh-keygen's own words.

    `ssh-keygen -y` derives the public half from the private file, with an empty passphrase
    given so that it never asks. Its output goes nowhere: its exit and what it says of a file
    it can't load are all that is read. That half is the key ssh offers, whatever an
    `id_ed25519.pub` beside the file holds, so exit 3 is right about it; the block prints the
    same derivation as the key to add, never that file (#1144).
    Within 30 s: a load takes well under one, and a hang ends there."""
    key = staged.selftest_key(paths)  # the file ssh is given
    load = ["/usr/bin/ssh-keygen", "-y", "-P", "", "-f", key]
    try:
        system.run(load, "loading the selftest's key", user=staged.SELFTEST_USER, timeout=30)
    except Refused as exc:
        raise Refused(
            f"{staged.SELFTEST_USER} can't load its own key, {key}, without a prompt: {exc}. "
            "Nothing was tried, and that is no key to add on GitHub until it loads"
        ) from None


def push_check(paths: Paths, system: System, scratch: str) -> None:
    """The selftest's key pushes to the scratch repository: asked with a push that sends
    nothing (`--dry-run`: git still connects, and asks the remote for `git-receive-pack`, the
    service of a push), as `zab-files-selftest`, with the ssh command, the host keys and the
    probe commit of the staged checks' own pushes (`staged.probing`). To a ref named by that
    commit, whose nonce is new each time: no ref the repository holds can make git refuse it
    for another reason than the key (#1144's Codex review).

    What GitHub answers, as far as it was seen (docs/DECISIONS.md, the verification log,
    2026-11-29): a key it doesn't know is refused, `Permission denied (publickey)`, and one
    with write access passes. A deploy key without write access was not tried. A key that
    passed this and still couldn't push would fail the staged selftest's push, before the
    switch.

    `NoPush`, at which the block prints the key to add, is for that one refusal of the key
    (`KEY_REFUSED`), of a key that its user can load (`key_loads`): ssh says the same words
    when it had no key to offer. A push that failed otherwise (a name that doesn't resolve, a
    timeout, a host key that isn't GitHub's, a repository that isn't there, a key GitHub knows
    and gives no write access) says nothing of a key to add: an ordinary refusal, with git's
    own words, and nothing was tried either way (#1144's Codex review, rounds 6 and 7)."""
    with staged.probing(paths, scratch, update.RELEASE) as probe:
        sha = staged.probe_commit(system, probe)
        push = ("push", "--dry-run", "-q", staged.push_url(paths, probe))
        try:
            staged.probe_git(system, probe, *push, f"{sha}:refs/zab/shares/probe-{sha}")
        except Refused as exc:
            where = f"{probe.org}/{probe.scratch}"
            if KEY_REFUSED in str(exc):
                key_loads(paths, system)  # or the refusal is this host's own, never NoPush
                raise NoPush(f"the selftest's key can't push to {where} yet: {exc}") from None
            raise Refused(
                f"the selftest's key couldn't be tried on {where}: {exc}. Nothing was tried, "
                "and nothing changed"
            ) from None


def floor_check(running: str) -> None:
    """Asked first (module doc): `running` is FLOOR or later, as the tag checks order releases
    (`tagcheck.vkey`: a candidate of FLOOR comes before FLOOR)."""
    if tagcheck.vkey(running) < tagcheck.vkey(FLOOR):  # FLOOR itself is taken
        raise Refused(
            f"{running} runs, a release before {FLOOR}, whose rollback the helper can't "
            "check: update this host by hand first (README, Updating a running server)"
        )


def floor_only(tree: str) -> int:
    """`--floor TREE`: the floor alone, of the release in TREE, read and no more, as any user.
    The block asks it before it changes anything, of this code rather than of a comparison of
    its own in shell, which would have to keep a candidate's suffix (#1146). 0 for a release a
    first install takes; 1, with why, for one before FLOOR, and for a tree that names no
    release, or whose version file this user can't read: none a first install takes. And 0
    for no directory at all, which only a first install cut between its switch's renames
    leaves (the block stops before the floor at no directory with no first install's mark):
    root's first install puts the release back first, then asks again, and says."""
    try:
        running = update.version_of(tree)
        floor_check(running)
    except Refused as exc:
        if not os.path.isdir(tree):  # between a cut switch's renames: root's recovery's
            return 0
        print(f"{SAID} {exc}", file=sys.stderr)
        return 1
    return 0


def the_blocks(tag: tagcheck.Tag, tag_id: str) -> None:
    """Check 8 (module doc): the tag verified here is the object the block verified."""
    if tag.object != tag_id:
        raise Refused(f"{tag.name} is tag {tag.object}, not {tag_id}, which the block verified")


def as_installed(
    paths: Paths, system: System, config: update.Settings, release: str, tag_id: str
) -> dict[str, Any]:
    """`release`'s version is in place already: nothing to do when it is there as this helper
    installs it, which is how a first install cut in its last wait leaves it, and it works
    now. Each is asked afresh, never taken from what an earlier run left on disk:
    - the tag, fetched and verified as for an install (checks 6 to 8); what is in place must
      hold the helper, and be that tag's commit and files_tree, as staging recorded them
      (`REVISION`, `FILES_TREE`). A tree of that version staged by hand, from another commit
      or without the helper, is refused: the bootstrap's later steps would find no helper;
    - the service, as it is now (`switch.answering`: its unit active, `files.css` on its
      port): a boot since, at which it failed to start, is no release that runs (#1144's
      Codex review, round 4). Not its journal's line of its start, which a switch reads just
      after a restart: journald may have dropped it from a service long up, which is healthy
      all the same (round 5);
    - the selftest's key, by the push check: the block then says that key is on GitHub."""
    _repo, tag, _listed, tree = update.verified(paths, config, release)
    the_blocks(tag, tag_id)
    runs = switch.running_facts(paths, release)
    recorded = (runs["commit"], runs["files_tree"]) == (tag.commit, tree)
    if not (recorded and os.path.isfile(f"{paths.running}/{HELPER}")):
        # Two outcomes, and no third: this helper installs a release, or it refuses and
        # changes nothing. It never decides that someone installed this one by hand, which
        # would take a checkout it can't hold to the tag for the verified release (#1145).
        # What a maintainer who did update by hand does is the README's, and his own act.
        raise Refused(
            f"{release} runs here, but not as its helper installs it (no helper there, or a "
            f"REVISION or FILES_TREE that isn't {tag.name}'s): it isn't recorded as this helper "
            "records a release it installs, and this helper installs nothing over a release of "
            "its own version. Nothing was changed. "
            "After an update by hand: workshop/files/README.md, The in-band update's "
            "bootstrap, `After an update by hand`"
        )
    try:
        switch.answering(system)
    except Refused as exc:
        raise Refused(
            f"{release} is installed here, but zab-files doesn't pass its checks ({exc}): it "
            "is left as it is. See why (sudo journalctl -u zab-files -n 30 --no-pager), start "
            "it (sudo systemctl restart zab-files), then paste again"
        ) from None
    push_check(paths, system, config.scratch)
    return {"ok": True, "message": f"{release} runs already"}


def first(
    paths: Paths, system: System, config: update.Settings, release: str, tag_id: str,
    now: datetime.datetime,
) -> dict[str, Any]:  # fmt: skip
    """The first install of `release` (module doc): its outcome, as `update.run`'s. NoPush,
    Refused or TagRefused for what stops it before anything is tried: the lock, a recovery
    that is broken, that version running otherwise than as installed, the floor, a probe that
    can't be made."""

    def phase(name: str) -> None:  # in the status first: `main`'s stderr never fails
        update.report(paths, system, "", name)
        print(f"{SAID} {name}", file=sys.stderr, flush=True)

    def named(tag: tagcheck.Tag, tree: str) -> None:
        the_blocks(tag, tag_id)

    # The helper's state directory, which the update unit makes at its first start
    # (`StateDirectory=`): a first install comes before that unit. Root's, and 0711 whatever
    # the umask, as that unit's: Caddy reaches `status/` through it (#1144's Codex review).
    os.makedirs(paths.state, mode=0o711, exist_ok=True)
    os.chmod(paths.state, 0o711)  # noqa: S103 - searched, never listed: what is in it is 0600
    with update.locked(paths):
        update.settle(paths, system, now)  # a first install cut before: put right, and said
        running = update.running(paths)
        if running == release:
            return as_installed(paths, system, config, release, tag_id)
        floor_check(running)
        push_check(paths, system, config.scratch)
        outcome = update.outcome_of(
            lambda: update.install(paths, system, config, release, phase, named)
        )
        update.finish(paths, system, {"plan": "", "nonce": ""}, outcome, now)
        return outcome


def main(argv: list[str] | None = None) -> int:
    """The block's command (module doc): every line of it through `_Stderr`, and a hangup
    that reaches neither this process nor the commands an install runs, from before it starts
    (#1144's Codex review, round 2). Ignored, which a command inherits until it sets a handler
    of its own: git does, and at a hangup drops its lock files, goes on, and fails. So blocked
    as well: a command started by its argv inherits the mask too, and a blocked signal is
    delivered to no handler (the fresh review of #1144, B1). Which commands that covers, and
    which it wouldn't: the module doc.

    All as they were, once it has ended. The mask first, while the hangup is still ignored: one
    that came meanwhile is pending, and is dropped there. The other way round, it would end
    this process at its last step, with the work done and an exit of 129.

    In the main thread: a signal's handler is set nowhere else. The two signal calls come
    first, so that a caller elsewhere gets Python's ValueError with nothing changed, no stream
    swapped and no descriptor open."""
    hangup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGHUP})
    stream = _Stderr()
    previous, sys.stderr = sys.stderr, stream
    try:
        return _main(argv)
    finally:
        sys.stderr = previous
        stream.close()
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        signal.signal(signal.SIGHUP, hangup or signal.SIG_DFL)


def _main(argv: list[str] | None) -> int:
    p = argparse.ArgumentParser(prog="zab-files-first-install")
    p.add_argument("release", nargs="?", default="", help="the release to install, vX.Y.Z[rcN]")
    p.add_argument("tag", nargs="?", default="", help="its tag object's ID, as the block verified")
    asks = "ask only whether the release in TREE (/opt/zab-files) is one a first install takes"
    p.add_argument("--floor", metavar="TREE", help=f"{asks}: nothing is installed, or changed")
    args = p.parse_args(argv)
    if args.floor is not None and not (args.release or args.tag):
        return floor_only(args.floor)
    named = tagcheck.VERSION_RE.fullmatch(args.release) and tagcheck.COMMIT_RE.fullmatch(args.tag)
    if args.floor is not None or not named:
        p.error("a release's name and its tag object's ID, or --floor TREE alone")
    os.umask(0o077)  # the update unit's UMask
    paths = Paths()
    now = datetime.datetime.now(datetime.UTC)
    try:
        found = first(paths, System(paths), update.settings(paths), args.release, args.tag, now)
    except (Refused, tagcheck.TagRefused) as exc:  # nothing was tried
        print(f"{SAID} {exc}", file=sys.stderr)
        if isinstance(exc, switch.Broken):
            print(f"{SAID} {BROKEN}", file=sys.stderr)
        return NO_PUSH if isinstance(exc, NoPush) else 1
    except OSError as exc:  # the lock: no state directory, a link
        print(f"{SAID} {exc.filename or 'a file'}: {exc.strerror}", file=sys.stderr)
        return 1
    except Exception as exc:  # one line, never a traceback, as the helper's own run ends
        # Not "nothing was changed": this can come after the recovery put a cut switch right,
        # or after an install whose record couldn't be written. What holds wherever it comes
        # from is that nothing more is done, and that the next paste starts from what the
        # host holds (the recovery, then `runs already` or the install).
        print(f"{SAID} internal error: {type(exc).__name__}: it stopped there, and a paste "
              "again starts from what the host holds now", file=sys.stderr)  # fmt: skip
        return 1
    print(f"{SAID} {found['message']}", file=sys.stderr)
    if found.get("phase") == "broken":
        print(f"{SAID} {BROKEN}", file=sys.stderr)
    for line in found.get("first_checks", []):  # the service's own, 5½ minutes on (README 7)
        print(f"{SAID} first check: {line}", file=sys.stderr)
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
