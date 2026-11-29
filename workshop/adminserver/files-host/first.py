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

It runs outside the update unit's sandbox, with that unit's umask. Its exit: 0, the release
runs; `NO_PUSH`, the key can't push yet, and nothing was tried; 1, refused, rolled back or
broken, as its last line says. A terminal that went away changes neither the outcome nor the
exit (`_Stderr`), and ends nothing: the hangup is ignored, here and in every command this
runs, so that an install whose SSH session was lost goes on to its end by itself, switched and
checked, or rolled back. The next paste finds it at work (the helper's lock), or done.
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
#: The helper, in a release that has one: part of what "runs already" asks (`as_installed`).
HELPER = "workshop/adminserver/files-host/update.py"


class NoPush(Refused):
    """The selftest's key can't push to the scratch repository yet: nothing was tried."""


class _Stderr:
    """The deployer's terminal for a whole run, best effort and unbuffered: this file's lines,
    the helper's own (`update.settle`) and argparse's. A terminal that went away changes no
    outcome, and no exit status: a stream that kept what it couldn't write would fail Python's
    flush at exit, which then ends 120 whatever `main` returned (#1144's Codex review)."""

    def write(self, text: str) -> int:
        with contextlib.suppress(OSError):
            os.write(2, text.encode("utf-8", "replace"))
        return len(text)

    def flush(self) -> None:
        pass


def push_check(paths: Paths, system: System, scratch: str) -> None:
    """The selftest's key pushes to the scratch repository: asked with a push that sends
    nothing (`--dry-run`: git still opens the remote's `git-receive-pack`, the service a key
    needs write access for), as `zab-files-selftest`, with the ssh command, the host keys and
    the probe commit of the staged checks' own pushes (`staged.probing`). To a ref named by
    that commit, whose nonce is new each time: no ref the repository holds can make git refuse
    it for another reason than the key (#1144's Codex review). A key that passed this and
    still couldn't push would fail the staged selftest's push, before the switch."""
    with staged.probing(paths, scratch, update.RELEASE) as probe:
        sha = staged.probe_commit(system, probe)
        push = ("push", "--dry-run", "-q", staged.push_url(paths, probe))
        try:
            staged.probe_git(system, probe, *push, f"{sha}:refs/zab/shares/probe-{sha}")
        except Refused as exc:
            where = f"{probe.org}/{probe.scratch}"
            raise NoPush(f"the selftest's key can't push to {where} yet: {exc}") from None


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
        raise Refused(
            f"{release} runs here, but not as its helper installs it (no helper there, or a "
            f"REVISION or FILES_TREE that isn't {tag.name}'s): it was staged by hand, and "
            "nothing was changed. Update it by hand as that release's README says (Updating "
            "a running server), which stages the helper: the bootstrap takes it from there"
        )
    try:
        switch.answering(system)
    except Refused as exc:
        raise Refused(
            f"{release} is installed here, but zab-files doesn't pass its checks ({exc}), and "
            "nothing was changed. See why (sudo journalctl -u zab-files -n 30 --no-pager), "
            "start it (sudo systemctl restart zab-files), then paste again"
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
        if tagcheck.vkey(running) < tagcheck.vkey(FLOOR):
            raise Refused(
                f"{running} runs, a release before {FLOOR}, whose rollback the helper can't "
                "check: update this host by hand first (README, Updating a running server)"
            )
        push_check(paths, system, config.scratch)
        outcome = update.outcome_of(
            lambda: update.install(paths, system, config, release, phase, named)
        )
        update.finish(paths, system, {"plan": "", "nonce": ""}, outcome, now)
        return outcome


def main(argv: list[str] | None = None) -> int:
    """The block's command (module doc): every line of it through `_Stderr`, and a hangup
    ignored from before the install starts, which the commands it runs inherit (#1144's Codex
    review). Both as they were, once it has ended."""
    previous, sys.stderr = sys.stderr, _Stderr()
    hangup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        return _main(argv)
    finally:
        signal.signal(signal.SIGHUP, hangup or signal.SIG_DFL)
        sys.stderr = previous


def _main(argv: list[str] | None) -> int:
    p = argparse.ArgumentParser(prog="zab-files-first-install")
    p.add_argument("release", help="the release to install, vX.Y.Z (or vX.Y.ZrcN)")
    p.add_argument("tag", help="the ID of its tag object, as the bootstrap's block verified it")
    args = p.parse_args(argv)
    if not (tagcheck.VERSION_RE.fullmatch(args.release) and tagcheck.COMMIT_RE.fullmatch(args.tag)):
        p.error("a release's name and its tag object's ID")
    os.umask(0o077)  # the update unit's UMask
    paths = Paths()
    now = datetime.datetime.now(datetime.UTC)
    try:
        found = first(paths, System(paths), update.settings(paths), args.release, args.tag, now)
    except (Refused, tagcheck.TagRefused) as exc:  # nothing was tried
        print(f"{SAID} {exc}", file=sys.stderr)
        return NO_PUSH if isinstance(exc, NoPush) else 1
    except OSError as exc:  # the lock: no state directory, a link
        print(f"{SAID} {exc.filename or 'a file'}: {exc.strerror}", file=sys.stderr)
        return 1
    print(f"{SAID} {found['message']}", file=sys.stderr)
    for line in found.get("first_checks", []):  # the service's own, 5½ minutes on (README 7)
        print(f"{SAID} first check: {line}", file=sys.stderr)
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
