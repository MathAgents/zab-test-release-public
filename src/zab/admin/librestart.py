"""Library updates into the zab units, at the bots' quiet moment (docs/ADMIN.md §1.9; #1186).

needrestart restarts no zab unit itself (`workshop/adminserver/needrestart.conf`, which deploy.sh
installs). The bots take an update up instead, with no privilege of their own:

- **Due** (`due`): apt's newest run that upgraded, reinstalled, downgraded or removed a package
  ended (`/var/log/apt/history.log`, 0644, and the month before, `history.log.1.gz`: `upgraded`;
  a library replaced by another package is the old one's removal, #1226) after
  the oldest start of the long-running zab units that run (`systemctl show`'s
  `ActiveEnterTimestamp`, which any user may read: `units`). An upgrade that touched none of
  their libraries costs one restart at a quiet moment, which is harmless. While apt runs (a
  `Start-Date` with no `End-Date` yet), nothing is due.
- **A look** every `EVERY`, the first `FIRST` after the bots' start; while one is due, a round at
  the first quiet moment, at most once in `GAP`, unattended-upgrades' own pace:
- **Quiet** (`Planning.hold_round`): no plan being planned, approved or applying, none handed to
  the runner, no task of the planner's (a request or a `!status` until its answer is posted),
  no tick (a month-end warning DM), no disk growing. Under the hold, apt's history is read
  again: an apt run under way, or `apt-daily-upgrade.service` active (unattended-upgrades runs
  its upgrades as several apt runs), or no answer on whether it is, defers the round, and units
  all started since skip it.
  The round then holds every
  workshop, as `!upgrade-server`'s apply does (§2.4 step 5): an approval is answered `busy:`, and
  no month-end run or disk growth starts. A plan may still be requested and planned.
- **The others:** the bot rewrites `restart-request` in its state, which starts
  `zab-admin-restart.service` (root, one fixed `systemctl try-restart` of the collector, the
  console, the waker and the starter's service). Each of them that ran before and is active
  under another `InvocationID` after was restarted (the waker catches up on what it missed
  meanwhile, §1.2). The bot waits until each has, `RUN_WAIT` at most; one that hasn't by then
  wasn't. It
  never reads the oneshot's own state: a oneshot that ended well may be unloaded, its
  properties gone.
- **The record:** a `lib_restart` audit record (§2.8), with when apt last upgraded, the units
  that ran from before it, those restarted and those not, `bots`, whether the bots restart, and
  `at`, the round's time; and the log's line.
- **The bots:** when the bot itself started before that upgrade, it restarts itself (SIGTERM,
  then systemd's `Restart=always`), as after a `!new-workshop` (§2.9), still holding every
  workshop, once quiet again (a request or a `!status` made during the round, which the restart
  would cut), `SETTLE` at most. Past it, the hold ends, and the bots restart at the next quiet
  moment (`bots_due`), with no round. Otherwise the hold ends with the round.

A round whose units didn't all restart within `RUN_WAIT` is recorded so (`incomplete`), and
counts for `GAP` as any. Each round's record is read back at the bots' start (`observe`), so a
restart keeps `GAP`.
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import os
import subprocess
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from zab.admin.runner import TIMEOUT

if TYPE_CHECKING:
    from zab.admin.bot import AdminServer

LOG = logging.getLogger(__name__)
EVENT = "lib_restart"
SYSTEMCTL = "/usr/bin/systemctl"
BOT = "zab-admin-bot.service"
#: What `zab-admin-restart.service` restarts (its ExecStart, which a test keeps equal).
OTHERS = (
    "zab-admin-collector.service",
    "zab-console.service",
    "zab-waker.service",
    "zab-admin-starter.service",
)
UNITS = (BOT, *OTHERS)
#: unattended-upgrades' own unit: its upgrades are several apt runs, with gaps between them.
APT_UNIT = "apt-daily-upgrade.service"
HISTORY = Path("/var/log/apt/history.log")  # and its month before, `.1.gz` (logrotate's)
REQUEST = "restart-request"  # in the bots' state; tmpfiles.conf makes it
FIRST, EVERY, POLL = 300.0, 1800.0, 30.0  # seconds: the first look, between looks, between tries
GAP = 86400.0  # at most one round a day
#: The bots' restart waits this long at most for quiet: past `!status`'s timeout, 15 minutes
#: (`runner.TIMEOUT`), with room for its answer.
SETTLE = TIMEOUT + 60.0
RUN_WAIT = 300.0  # for the others' restarts: four at once, each a stop and a start
RUN_POLL = 1.0
STALE_RUN = 3600.0  # an apt run with no End-Date this old was cut: counted as ended
SHOW_SECONDS = 30.0
#: The changes in an apt run that replace or remove a package's files: a library replaced by
#: another package is the new one's `Install:` and, when the old package is removed, the old
#: one's `Remove:` or `Purge:` (#1226). A package installed anew that takes over another's files
#: with `Replaces:`, and leaves the other installed, can log only its `Install:`, not counted
#: (Codex on #1245); an upgrade that does so logs `Upgrade:`, which is.
CHANGES = ("Upgrade:", "Reinstall:", "Downgrade:", "Remove:", "Purge:")
RUNNING = ("active", "activating", "reloading")
#: A unit's ActiveState once it has restarted: not `activating`, which a unit waiting to retry
#: a failed start (`auto-restart`) shows too (Codex round 1 on #1211).
RESTARTED = ("active", "reloading")
APT_RUNS = "apt runs"  # `upgraded`'s answer while an apt run has no End-Date yet

Run = Callable[..., subprocess.CompletedProcess]


def _apt_time(text: str) -> float | None:
    """apt's `2026-12-04  06:14:52`, in the server's local time, as apt writes it."""
    try:
        return time.mktime(time.strptime(" ".join(text.split()), "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def upgraded(history: Path = HISTORY, now: float | None = None) -> float | str | None:
    """When apt's newest run that changed a package's files (`CHANGES`) ended, from the history
    and its month before; `APT_RUNS` while the newest run has no end yet, unless it started
    `STALE_RUN` ago (cut: counted as ended at its start); None for none."""
    texts = []
    for path in (Path(f"{history}.1.gz"), history):  # the older first
        try:
            data = path.read_bytes()
            texts.append((gzip.decompress(data) if path.suffix == ".gz" else data).decode())
        except (OSError, EOFError, gzip.BadGzipFile, UnicodeDecodeError):
            continue
    newest: float | None = None
    start: float | None = None  # the start of a run with no end yet
    changed = False
    for line in "\n".join(texts).splitlines():
        if line.startswith("Start-Date:"):
            start, changed = _apt_time(line.removeprefix("Start-Date:")) or 0.0, False
        elif line.startswith(CHANGES):
            changed = True
        elif line.startswith("End-Date:"):
            at = _apt_time(line.removeprefix("End-Date:")) or start
            if changed and at is not None and (newest is None or at > newest):
                newest = at
            start = None
    if start is not None:  # the newest run has no end
        if (time.time() if now is None else now) - start < STALE_RUN:
            return APT_RUNS
        if changed and (newest is None or start > newest):
            newest = start
    return newest


def units(
    run: Run = subprocess.run, names: tuple[str, ...] = UNITS
) -> dict[str, tuple[str, float, str]]:
    """Each unit's ActiveState, ActiveEnterTimestamp (Unix seconds, 0 for none) and InvocationID,
    as `systemctl show` gives them to any user; {} when it can't say."""
    argv = [SYSTEMCTL, "show", "--timestamp=unix", "-p", "ActiveState",
            "-p", "ActiveEnterTimestamp", "-p", "InvocationID", *names]  # fmt: skip
    try:
        done = run(argv, capture_output=True, text=True, timeout=SHOW_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    blocks = done.stdout.strip("\n").split("\n\n")
    if done.returncode != 0 or len(blocks) != len(names):
        return {}
    found = {}
    for name, block in zip(names, blocks, strict=True):
        fields = dict(line.partition("=")[::2] for line in block.splitlines())
        entered = fields.get("ActiveEnterTimestamp", "").removeprefix("@")
        try:
            at = float(entered) if entered else 0.0
        except ValueError:
            at = 0.0
        found[name] = (fields.get("ActiveState", ""), at, fields.get("InvocationID", ""))
    return found


def outdated(states: dict[str, tuple[str, float, str]], upgrade: float) -> list[str]:
    """The units that run, and started before `upgrade`."""
    return [u for u, (state, at, _) in states.items() if state in RUNNING and at < upgrade]


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _epoch(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return None


class Rounds:
    """The bots' look at apt's history and the units' starts, and their round (module doc)."""

    def __init__(
        self, server: AdminServer, *, history: Path = HISTORY, command: Run = subprocess.run
    ) -> None:
        self.server, self.history, self.command = server, history, command
        self.request = Path(server.paths.state, REQUEST)
        self.last: float | None = None  # the last round's time, from the audit log at start
        self.upgrade: float | None = None  # the upgrade a look found due
        self.bots_due = False  # a round's bots' restart that found no quiet within SETTLE
        self.apt_unknown = False  # systemctl gave no state of `APT_UNIT`: said once (#1226)

    def observe(self, record: dict[str, Any]) -> None:
        """A `lib_restart` record: a round, whatever its outcome, at its `at`."""
        at = _epoch(record.get("at"))
        if record.get("event") == EVENT and at is not None:
            self.last = at if self.last is None else max(self.last, at)

    async def run(self) -> None:
        """A look every `EVERY`, the first `FIRST` after the start, none within `GAP` of the
        last round; while one is due, a round at the first quiet moment. A failure is logged,
        and the next try comes `POLL` later."""
        await asyncio.sleep(FIRST)
        look_at = 0.0
        while True:
            try:
                now = self.server.clock()
                due = now >= look_at or now < look_at - EVERY  # a clock set back looks at once
                if due and self.may(now):
                    look_at = now + EVERY
                    self.upgrade = await self.look()
                planner = self.server.planner
                if self.bots_due and planner is not None and planner.restart is not None:
                    if planner.hold_round():  # quiet: nothing to wait for any more
                        LOG.info("library updates: the bots restart to load theirs")
                        self.bots_due = False
                        planner.restart()
                if self.upgrade is not None and self.may(now) and planner is not None:
                    if planner.hold_round():
                        upgrade, self.upgrade = self.upgrade, None
                        await self.round(upgrade)
            except Exception as exc:
                LOG.warning("library updates: a look failed (%s)", type(exc).__name__)
            await asyncio.sleep(POLL)

    def may(self, now: float) -> bool:
        """No round within `GAP` of the last, unless the clock was set back past it."""
        return self.last is None or not 0 <= now - self.last < GAP

    async def look(self) -> float | None:
        """The upgrade that a running unit started before, if any (`due`)."""
        upgrade = await asyncio.to_thread(upgraded, self.history, self.server.clock())
        if not isinstance(upgrade, float) or await self.apt_runs():
            return None
        states = await asyncio.to_thread(units, self.command)
        if not states:
            LOG.warning("library updates: systemctl can't say when the units started")
            return None
        return upgrade if outdated(states, upgrade) else None

    async def round(self, upgrade: float) -> None:
        """The round, holding every workshop (module doc): the oneshot's restart, the record,
        then the bots' own restart or the hold's end."""
        planner = self.server.planner
        assert planner is not None
        restarting = False
        try:
            # afresh, under the hold (Codex round 1 on #1211): the look may be half an hour old
            fresh = await asyncio.to_thread(upgraded, self.history, self.server.clock())
            if fresh == APT_RUNS or await self.apt_runs():  # the round waits for apt's end
                self.upgrade = upgrade
                return
            if isinstance(fresh, float):
                upgrade = max(upgrade, fresh)
            before = await asyncio.to_thread(units, self.command)
            if not before:  # nothing to tell restarts by: no round, and the next look decides
                LOG.warning("library updates: systemctl can't say when the units started")
                return
            if not outdated(before, upgrade):  # restarted since, each: nothing to do
                return
            fields: dict[str, Any] = {"upgraded": _iso(upgrade)}
            fields["outdated"] = outdated(before, upgrade)
            ran = [u for u in OTHERS if before.get(u, ("",))[0] in RUNNING]
            restarted = await self.restart(ran, before)
            bots = BOT in fields["outdated"]
            outcome = "restarted" if len(restarted) == len(ran) else "incomplete"
            fields |= {"outcome": outcome, "restarted": restarted}
            fields |= {"unchanged": [u for u in ran if u not in restarted], "bots": bots}
            self.last = self.server.clock()
            fields["at"] = _iso(self.last)
            await self.server.audit(EVENT, **fields)
            LOG.info("library updates: %s", _said(fields))
            if not bots:
                return
            if planner.restart is None:
                LOG.warning("library updates: restart the bots to load theirs")
                return
            deadline = time.monotonic() + SETTLE
            while not planner.quiet(holding=True):  # a request made meanwhile, a `!status`
                if time.monotonic() >= deadline:  # left for the next quiet moment
                    LOG.info("library updates: the bots restart at the next quiet moment")
                    self.bots_due = True
                    return
                await asyncio.sleep(RUN_POLL)
            LOG.info("library updates: the bots restart to load theirs")
            restarting = True
            planner.restart()
        finally:
            if not restarting:
                planner.release_round()

    async def restart(self, ran: list[str], before: dict[str, tuple[str, float, str]]) -> list[str]:
        """The others' restart, asked by a rewrite of the request: those of `ran` that run under
        another InvocationID than `before`, once all of them do, or `RUN_WAIT` on."""
        await asyncio.to_thread(self._ask)
        deadline, restarted = time.monotonic() + RUN_WAIT, []
        while len(restarted) < len(ran) and time.monotonic() < deadline:
            await asyncio.sleep(RUN_POLL)
            after = await asyncio.to_thread(units, self.command, OTHERS)
            restarted = [u for u in ran if u in after and after[u][0] in RESTARTED
                         and after[u][2] not in ("", before[u][2])]  # fmt: skip
        return restarted

    async def apt_runs(self) -> bool:
        """Whether unattended-upgrades runs now (`APT_UNIT` active): between two of its apt runs
        the history shows none under way. A query that fails, or gives no ActiveState, counts as
        running, so that the round waits (#1226); logged once until systemctl answers again."""
        found = await asyncio.to_thread(units, self.command, (APT_UNIT,))
        state = found.get(APT_UNIT, ("",))[0]
        if not state:
            if not self.apt_unknown:
                LOG.warning("library updates: systemctl can't say whether %s runs: deferred",
                            APT_UNIT)  # fmt: skip
            self.apt_unknown = True
            return True
        self.apt_unknown = False
        return state in RUNNING

    def _ask(self) -> None:
        """The request rewritten in place: its close after the write starts the oneshot."""
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self.request, flags, 0o600)
        try:
            os.write(fd, f"{_iso(self.server.clock())}\n".encode("ascii"))
        finally:
            os.close(fd)


def _said(fields: dict[str, Any]) -> str:
    """The log's line for a round's record."""
    said = f"apt upgraded at {fields['upgraded']}; started before: {', '.join(fields['outdated'])}"
    said += f"; restarted {', '.join(fields['restarted']) or 'none'}"
    said += (
        f"; unchanged, incomplete: {', '.join(fields['unchanged'])}" if fields["unchanged"] else ""
    )
    return said + ("; the bots restart" if fields["bots"] else "")
