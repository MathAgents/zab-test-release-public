"""The waker down (#717; ADMIN §1.2, §1.8): its status file as the waker writes it, its config as
the bots write it, and the workshop's bot's alert in its fleet-alerts channel."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from zab.admin import pages, wakerdown
from zab.admin.fleet import Ledger
from zab.admin.wakerdown import DOWN, DOWN_AFTER, MISSING, OFF, UP

from .botkit import HARVARD, audit_text, make_site

pytestmark = pytest.mark.integration
ALERTS = 44
OPT_IN = """starter = "/run/zab-admin-starter/start.sock"
[[workshop]]
name = "harvard-2026"
organizers_channel = 44
[[workshop.bots]]
name = "codex-bob"
instance_id = "i-0aaaaaaaaaaaaaaa1"
"""


@pytest.fixture
def site(tmp_path):
    site = make_site(tmp_path)
    text = site.config_path.read_text()
    site.config_path.write_text(
        text.replace(
            'name = "harvard-2026"\n', f'name = "harvard-2026"\nalerts_channel = {ALERTS}\n', 1
        )
    )
    opt_in(site, OPT_IN, site.clock.now - 3600)
    return site


@pytest.fixture
async def server(site):
    srv = site.server()
    await srv.start()
    yield srv
    await srv.close()


def opt_in(site, text, mtime):
    path = Path(site.paths.layout.waker) / "config.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    os.utime(path, (mtime, mtime))


def status(site, ready, written=None, **entry):
    """The status file, as `zab.waker.__main__.report` writes it; `ready` None leaves the key
    out, as a waker of an earlier release does."""
    shown = {"name": "harvard-2026", "checked_at": written, "bots": []} | entry
    if ready is not None:
        shown["ready_at"] = ready
    path = Path(site.paths.waker_status)
    path.parent.mkdir(exist_ok=True)
    written = site.clock.now if written is None else written
    path.write_text(json.dumps({"written_at": written, "workshops": [shown]}))


def state(site, workshop="harvard-2026", woken=False):
    config = f"{site.paths.layout.waker}/config.toml"
    return wakerdown.state(site.paths.waker_status, config, workshop, site.clock.now, woken)


def waker_end(on, rows, exit=0, ws="harvard-2026"):
    """A `!waker`'s `apply_end`, as the runner writes it, its rows as `targets`."""
    args = ["on" if on else "off", *rows]
    return {"event": "apply_end", "workshop": ws, "plan": "P-9", "verb": "waker", "args": args,
            "exit": exit, "targets": list(rows)}  # fmt: skip


def alerts(site):
    return [p for p in site.realm.posts(HARVARD) if p.get("topic") == wakerdown.TOPIC]


def records(site):
    text = audit_text(site.audit)
    rows = [json.loads(line) for line in text.splitlines()]
    return [r for r in rows if r["event"] == "waker"]


def test_down_means_no_ready_at_for_a_few_minutes(site):
    """`ready_at` moves only while a workshop's waker has run a minute: a waker killed at every
    start (Nov 1) rewrites the file, `written_at` fresh, but not that."""
    now = site.clock.now
    status(site, now - 60)
    assert state(site) == (UP, None)
    status(site, now - DOWN_AFTER - 1)  # written now, by a waker that never stays up
    assert state(site) == (DOWN, now - DOWN_AFTER - 1)
    status(site, now - DOWN_AFTER - 1, written=now - DOWN_AFTER - 1)  # no waker at all
    assert state(site) == (DOWN, now - DOWN_AFTER - 1)
    assert state(site, "zab-test") == (OFF, None)  # not opted in: nothing to say
    status(site, None, written=now - 30)  # an earlier release's file: its write stands in
    assert state(site) == (UP, None)
    status(site, None, written=now - DOWN_AFTER - 30)
    assert state(site) == (DOWN, now - DOWN_AFTER - 30)
    status(site, "damaged")  # its ready_at unusable: the config's write, an hour ago
    assert state(site) == (DOWN, now - 3600)
    Path(site.paths.waker_status).unlink()  # no file: the config's write
    assert state(site) == (DOWN, now - 3600)
    opt_in(site, OPT_IN, now - 60)  # just opted in: not yet
    assert state(site) == (UP, None)
    Path(site.paths.layout.waker, "config.toml").write_text("not = [toml")
    assert state(site) == ("", None)  # the config can't be read: nothing can be said


def test_status_and_the_console_say_since_when(site):
    now = site.clock.now
    config = f"{site.paths.layout.waker}/config.toml"
    status(site, now - 60)
    assert wakerdown.status_line(site.paths.waker_status, config, "harvard-2026", now) is None
    status(site, 1_799_990_000.0)
    line = wakerdown.status_line(site.paths.waker_status, config, "harvard-2026", now)
    assert line.startswith("⚠ waker down since 2027-01-15 05:13 UTC: ") and "`!start" in line
    ws = {"waker_down": "2027-01-15T05:13:20Z", "vms": []}
    shown = pages.workshop("harvard-2026", ws, [], now, user="olga")
    assert "waker down since 2027-01-15 05:13 UTC" in shown
    index = pages.index({"at": now, "workshops": {"harvard-2026": ws}}, ["harvard-2026"], now,
                        user="olga")  # fmt: skip
    assert "harvard-2026: waker down since 2027-01-15 05:13 UTC" in index
    assert "waker down" not in pages.workshop("harvard-2026", {"vms": []}, [], now, user="olga")


async def test_the_alert_goes_out_once_and_again_when_the_waker_is_back(site, server):
    """Once in the workshop's alerts channel, by its bot, and its record; nothing more while it
    stays down, a restart of the bots included; then "back", once."""
    since = site.clock.now - DOWN_AFTER - 60
    status(site, since)
    await server.waker.check()
    (alert,) = alerts(site)
    assert alert["to"] == str(ALERTS)
    assert "**waker down since 2027-01-15 07:54 UTC:**" in alert["content"]
    assert "harvard-2026" in alert["content"] and "ADMIN §1.8" in alert["content"]
    (record,) = records(site)
    assert (record["workshop"], record["state"], record["since"]) == ("harvard-2026", DOWN, since)
    assert type(record["alert"]) is int
    await server.waker.check()
    await server.close()
    restarted = site.server()
    await restarted.start()
    try:
        await restarted.waker.check()
        assert len(alerts(site)) == 1 and len(records(site)) == 1
        status(site, site.clock.now)
        await restarted.waker.check()
        back = alerts(site)[-1]
        assert back["content"].startswith("✅ **waker back** at 2027-01-15 08:00 UTC, down since ")
        assert [r["state"] for r in records(site)] == [DOWN, UP]
        await restarted.waker.check()
        assert len(alerts(site)) == 2
    finally:
        await restarted.close()


async def test_a_refused_alert_is_posted_again_and_an_opt_out_ends_it(site, server, monkeypatch):
    """A post Zulip surely never took (a 4xx) is made again on the next pass; then the waker,
    opted out while down, gets no "back", and a record ends the alert."""
    status(site, site.clock.now - DOWN_AFTER - 60)
    bot = next(b for b in server.bots if b.workshop and b.workshop.name == "harvard-2026")
    deliver, refused = bot.deliver, []

    async def refusing(**params):
        if not refused:
            refused.append(params)
            return None, True  # a 4xx: it never landed
        return await deliver(**params)

    monkeypatch.setattr(bot, "deliver", refusing)
    await server.waker.check()
    assert refused and alerts(site) == [] and records(site) == []
    await server.waker.check()
    assert len(alerts(site)) == 1
    opt_in(site, OPT_IN.replace("harvard-2026", "zab-test"), site.clock.now)  # opted out
    await server.waker.check()
    assert len(alerts(site)) == 1 and [r["state"] for r in records(site)] == [DOWN, OFF]


async def test_an_alert_that_may_have_landed_is_not_posted_twice(site, server):
    """A 5xx may hide a post that landed (`AdminBot.deliver`): the alert counts as made, its
    record has no message ID, and the next pass posts nothing more."""
    status(site, site.clock.now - DOWN_AFTER - 60)
    site.realm.broken.add(HARVARD)
    await server.waker.check()
    (record,) = records(site)
    assert (record["state"], record["alert"]) == (DOWN, None)
    site.realm.broken.clear()
    await server.waker.check()
    assert alerts(site) == [] and len(records(site)) == 1


async def test_an_alert_cut_short_is_recorded_and_never_posted_again(site, server, monkeypatch):
    """Codex round 3 on #732: a post cancelled before Zulip's answer (the bots' stop) may have
    landed. Its record goes first, with no message ID, and the next pass posts nothing; the
    pass itself has no timeout to cut a slow post short."""
    status(site, site.clock.now - DOWN_AFTER - 60)
    bot = next(b for b in server.bots if b.workshop and b.workshop.name == "harvard-2026")
    started = asyncio.Event()

    async def slow(**params):
        started.set()
        await asyncio.Event().wait()  # Zulip took it; its answer never comes

    monkeypatch.setattr(bot, "deliver", slow)
    task = asyncio.create_task(server.waker.check())
    await started.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    (record,) = records(site)
    assert (record["state"], record["alert"]) == (DOWN, None)
    monkeypatch.undo()
    await server.waker.check()
    assert alerts(site) == [] and len(records(site)) == 1


async def test_a_workshop_without_an_alerts_channel_gets_no_alert(site, server):
    opt_in(site, OPT_IN.replace("harvard-2026", "zab-test"), site.clock.now - 3600)
    await server.waker.check()  # zab-test's waker is down, but it has no alerts channel
    assert site.realm.posts(HARVARD) == [] and records(site) == []


# ----------------------------------------------------------------- a missing config (#1178)

BOB = frozenset({"bob"})  # the rows on in the record: OPT_IN's bob


def unconfigured(site):
    Path(site.paths.layout.waker, "config.toml").unlink()


def test_the_ledger_keeps_each_rows_last_waker():
    """#1178: each row's last successful `!waker`, whatever its selection, and an
    `!adopt-spare`'s row while the fleet's waker is on (Codex on #1189), until a `!teardown` or
    `!retire` may remove its VM; a failed one, or another workshop's, changes nothing."""
    ledger = Ledger()
    ledger.observe(waker_end(True, ["alice", "bob", "zab-spare-1"]))
    ledger.observe(waker_end(False, ["alice"]))
    ledger.observe(waker_end(True, ["carol"], exit=1))
    ledger.observe(waker_end(True, ["dave"], ws="zab-test"))
    assert ledger.workshop("harvard-2026").woken == {"bob"}
    adopted = {"event": "apply_end", "workshop": "harvard-2026", "plan": "P-11",
               "verb": "adopt-spare", "args": ["erin"], "exit": 0,
               "targets": ["erin", "zab-spare-1"]}  # fmt: skip
    ledger.observe(adopted)  # the fleet's waker isn't on: no opt-in
    assert ledger.workshop("harvard-2026").woken == {"bob"}
    copy = ledger.copy_of("harvard-2026")
    ledger.observe({"event": "apply_start", "workshop": "harvard-2026", "plan": "P-10",
                    "verb": "teardown", "targets": ["bob"]})  # fmt: skip
    assert ledger.workshop("harvard-2026").woken == set()
    assert copy.workshop("harvard-2026").woken == {"bob"}  # a copy of its own
    ledger.observe(waker_end(True, ["all", "alice"]))  # the fleet's waker on
    ledger.observe(adopted | {"plan": "P-12"})
    assert ledger.workshop("harvard-2026").woken == {"alice", "erin"}


def test_a_missing_config_with_rows_on_is_missing_not_off(site):
    """#1178: the record has rows with the waker on, but the config, missing or not, names none
    of them (per row: Codex on #1189): `MISSING`, with its `!status` line. A config that can't
    be read stays "nothing can be said", with a line saying so where rows are on. The good case
    is unchanged."""
    now = site.clock.now
    config = Path(site.paths.layout.waker, "config.toml")
    status(site, now - 60)
    assert state(site, woken=BOB) == (UP, None)
    line = wakerdown.status_line
    assert line(site.paths.waker_status, str(config), "harvard-2026", now, BOB) is None
    assert state(site, woken={"alice"}) == (MISSING, None)  # it names bob alone in harvard-2026
    config.unlink()
    assert state(site) == (OFF, None)  # no row on in the record: opted out, nothing to say
    assert state(site, woken=BOB) == (MISSING, None)
    shown = line(site.paths.waker_status, str(config), "harvard-2026", now, BOB)
    assert shown == wakerdown.MISSING_LINE and shown.startswith("⚠ waker config missing: ")
    opt_in(site, OPT_IN.replace("harvard-2026", "zab-test"), now - 60)  # another workshop's
    assert state(site, woken=BOB) == (MISSING, None)
    assert state(site, "zab-test", woken=BOB) == (UP, None)
    config.write_text("not = [toml")
    assert state(site, woken=BOB) == ("", None)
    shown = line(site.paths.waker_status, str(config), "harvard-2026", now, BOB)
    assert shown == wakerdown.UNREAD_LINE and shown.startswith("⚠ waker config unreadable: ")
    assert line(site.paths.waker_status, str(config), "harvard-2026", now) is None  # no row on


async def test_a_missing_config_alerts_once_and_then_says_what_follows(site, server):
    """#1178: the config gone while bob's waker is on in the record: one alert, on the second
    pass in a row, kept across a restart of the bots; restored while the waker isn't serving,
    the down alert; then "back"."""
    await server.audit(**waker_end(True, ["bob"]))
    status(site, site.clock.now)
    await server.waker.check()
    assert alerts(site) == []  # the good case: serving
    unconfigured(site)
    await server.waker.check()
    assert alerts(site) == []  # once: perhaps a `!waker off` not yet recorded (Codex on #1189)
    await server.waker.check()
    (alert,) = alerts(site)
    assert alert["content"].startswith("⚠ **waker config missing:** the server's record has")
    assert "harvard-2026" in alert["content"] and "ADMIN §1.8" in alert["content"]
    assert [r["state"] for r in records(site)] == [MISSING]
    await server.close()
    restarted = site.server()
    await restarted.start()
    try:
        await restarted.waker.check()
        assert len(alerts(site)) == 1
        opt_in(site, OPT_IN, site.clock.now - 3600)  # back, but the waker hasn't served since
        status(site, site.clock.now - DOWN_AFTER - 60)
        await restarted.waker.check()
        assert alerts(site)[-1]["content"].startswith("⚠ **waker down since ")
        status(site, site.clock.now)
        await restarted.waker.check()
        assert alerts(site)[-1]["content"].startswith("✅ **waker back** at ")
        assert [r["state"] for r in records(site)] == [MISSING, DOWN, UP]
    finally:
        await restarted.close()


def no_status(site):
    Path(site.paths.waker_status).unlink(missing_ok=True)


async def test_a_restored_config_is_back_only_once_the_waker_serves_it(site, server):
    """Codex on #1189: a config just written again counts as served for a start's grace
    (`state`), and after a loss the status file has no entry for the workshop: no "back" then,
    which waits for the waker's own `ready_at`."""
    await server.audit(**waker_end(True, ["bob"]))
    unconfigured(site)
    no_status(site)
    await server.waker.check()
    await server.waker.check()
    assert len(alerts(site)) == 1
    opt_in(site, OPT_IN, site.clock.now)  # just restored; the waker hasn't served it
    await server.waker.check()
    assert len(alerts(site)) == 1 and [r["state"] for r in records(site)] == [MISSING]
    status(site, site.clock.now)  # it serves
    await server.waker.check()
    assert alerts(site)[-1]["content"].startswith("✅ **waker back** at ")


async def test_a_waker_off_seen_before_its_record_alerts_nothing(site, server):
    """Codex on #1189: a `!waker off` of the last rows writes the config seconds before its
    `apply_end`; a pass in between sees them missing, once, and the next one sees them off."""
    await server.audit(**waker_end(True, ["bob"]))
    unconfigured(site)  # the off's write
    await server.waker.check()
    await server.audit(**waker_end(False, ["bob"]))  # its record
    await server.waker.check()
    await server.waker.check()
    assert alerts(site) == [] and records(site) == []


@pytest.mark.parametrize("kind", [DOWN, MISSING])
async def test_an_outage_after_an_opt_out_and_back_alerts_again(site, server, kind):
    """The review of #1189, B1: alerted, then opted out (no "back"), opted in again, then the
    same outage again, with no restart of the bots between: a second alert."""
    out, back = OPT_IN.replace("harvard-2026", "zab-test"), OPT_IN
    if kind == DOWN:
        status(site, site.clock.now - DOWN_AFTER - 60)
    else:
        await server.audit(**waker_end(True, ["bob"]))
        unconfigured(site)
    for _ in range(2):
        await server.waker.check()
    assert len(alerts(site)) == 1
    if kind == DOWN:
        opt_in(site, out, site.clock.now)  # opted out
    else:
        await server.audit(**waker_end(False, ["bob"]))
    await server.waker.check()
    if kind == DOWN:
        opt_in(site, back, site.clock.now - 3600)  # opted in again, and down again
    else:
        await server.audit(**waker_end(True, ["bob"]))  # on again, the config still gone
    for _ in range(2):
        await server.waker.check()
    assert len(alerts(site)) == 2, [p["content"][:40] for p in alerts(site)]
    assert [r["state"] for r in records(site)] == [kind, OFF, kind]


async def test_a_waker_down_while_rows_are_missing_is_said_too(site, server):
    """#1200: alice's waker on in the record, the config naming bob alone: MISSING. Then the
    waker's heartbeat goes stale for bob, whom the config still names: `!status` says both, and
    a second alert says the waker is down too; back for bob, a third says so, the config still
    missing alice; then all back, one "back"."""
    await server.audit(**waker_end(True, ["alice"]))
    status(site, site.clock.now)
    for _ in range(2):
        await server.waker.check()
    (missing,) = alerts(site)
    assert missing["content"].startswith("⚠ **waker config missing:**")
    stale = site.clock.now - DOWN_AFTER - 60
    status(site, stale)
    assert state(site, woken={"alice"}) == (wakerdown.BOTH, stale)
    config = f"{site.paths.layout.waker}/config.toml"
    line = wakerdown.status_line(site.paths.waker_status, config, "harvard-2026",
                                 site.clock.now, {"alice"})  # fmt: skip
    assert line == f"{wakerdown.MISSING_LINE}\n{wakerdown.down_line(stale)}"
    await server.waker.check()
    down = alerts(site)[-1]["content"]
    assert down.startswith(f"⚠ **waker down since {wakerdown.utc(stale)}** for the rows of")
    assert "config missing" not in down  # said already
    await server.waker.check()
    assert len(alerts(site)) == 2  # once
    status(site, site.clock.now)  # bob served again; alice still missing
    await server.waker.check()
    assert alerts(site)[-1]["content"].startswith("✅ **waker back** at ")
    assert "still misses the others" in alerts(site)[-1]["content"]
    assert [r["state"] for r in records(site)] == [MISSING, wakerdown.BOTH, MISSING]
    opt_in(site, OPT_IN.replace('"codex-bob"', '"codex-alice"'), site.clock.now - 3600)
    await server.waker.check()
    assert [r["state"] for r in records(site)][-1] == UP and len(alerts(site)) == 4


async def test_a_missing_config_and_a_down_waker_at_once_are_one_alert(site, server):
    """#1200: both at the same pass: one alert saying both, after the missing config's second
    pass; kept across a restart of the bots."""
    await server.audit(**waker_end(True, ["alice"]))
    status(site, site.clock.now - DOWN_AFTER - 60)
    for _ in range(2):
        await server.waker.check()
    (alert,) = alerts(site)
    assert alert["content"].startswith("⚠ **waker config missing:**")
    assert "\n\n⚠ **waker down since " in alert["content"]
    await server.close()
    restarted = site.server()
    await restarted.start()
    try:
        await restarted.waker.check()
        assert len(alerts(site)) == 1 and records(site)[-1]["state"] == wakerdown.BOTH
    finally:
        await restarted.close()


async def both_alerted(site, server):
    """alice's waker on in the record, the config naming bob alone, bob's heartbeat stale:
    `missing+down`, alerted in one post (#1200)."""
    await server.audit(**waker_end(True, ["alice"]))
    status(site, site.clock.now - DOWN_AFTER - 60)
    for _ in range(2):
        await server.waker.check()
    assert [r["state"] for r in records(site)] == [wakerdown.BOTH]


@pytest.mark.parametrize("how", ["deleted", "rewritten"])
async def test_no_back_after_missing_and_down_without_the_wakers_word(site, server, how):
    """The review of #1215, B1: from `missing+down`, the config deleted (no rows named, so
    `MISSING`), or written again while the status file has no entry for the workshop (its
    fresh write looks served for a start's grace): no "back" while the waker says nothing."""
    await both_alerted(site, server)
    if how == "deleted":
        unconfigured(site)
    else:
        no_status(site)
        opt_in(site, OPT_IN, site.clock.now)
    assert state(site, woken={"alice"})[0] == MISSING
    for _ in range(2):
        await server.waker.check()
    assert len(alerts(site)) == 1 and [r["state"] for r in records(site)] == [wakerdown.BOTH]


async def test_the_config_back_while_the_waker_is_down_says_so(site, server):
    """The review of #1215, B2: from `missing+down`, the config names alice again while the
    waker is still down: one post saying the config names the recorded rows and the waker is
    still down, never the down alert again."""
    await both_alerted(site, server)
    stale = site.clock.now - DOWN_AFTER - 60
    opt_in(site, OPT_IN.replace('"codex-bob"', '"codex-alice"'), site.clock.now - 3600)
    status(site, stale)
    await server.waker.check()
    text = alerts(site)[-1]["content"]
    assert text == wakerdown.config_back_text("harvard-2026", stale, {"alice"}, {"alice"})
    assert text.startswith(
        "⚠ **waker config:** it now names every row of harvard-2026 the record has with the"
        " waker on, but the waker is still down since "
    )
    assert [r["state"] for r in records(site)] == [wakerdown.BOTH, DOWN]


async def test_a_waker_on_while_rows_are_missing_says_what_changed(site, server):
    """#1223 (Codex on #1215): from `missing+down`, `!waker on carol` makes the config name a
    recorded row, so it is no longer missing, but alice, still on in the record, stays out of
    it. The post says the config names one of the two, and that alice stays out, never that
    the config names the workshop's rows again."""
    await both_alerted(site, server)
    stale = site.clock.now - DOWN_AFTER - 60
    carol = (
        OPT_IN + '[[workshop.bots]]\nname = "codex-carol"\ninstance_id = "i-0aaaaaaaaaaaaaaa3"\n'
    )
    opt_in(site, carol, site.clock.now - 60)
    await server.audit(**waker_end(True, ["carol"]))
    status(site, stale)
    await server.waker.check()
    text = alerts(site)[-1]["content"]
    assert text == wakerdown.config_back_text("harvard-2026", stale, {"carol"}, {"alice", "carol"})
    assert text.startswith("⚠ **waker config:** it now names 1 of the 2 rows of harvard-2026 the")
    assert "The other one stays out of it (alice): its VM won't wake" in text
    assert "rows again" not in text
    assert [r["state"] for r in records(site)] == [wakerdown.BOTH, DOWN]


async def test_down_then_missing_says_the_named_rows_wake_again(site, server):
    """The review of #1215, N1: down for bob, then the record's rows missing from the config
    while the waker serves bob again: the missing alert, and that the rows still named wake."""
    await server.audit(**waker_end(True, ["bob"]))
    status(site, site.clock.now - DOWN_AFTER - 60)
    await server.waker.check()
    assert [r["state"] for r in records(site)] == [DOWN]
    await server.audit(**waker_end(False, ["bob"]))
    await server.audit(**waker_end(True, ["alice"]))  # the config still names bob alone
    status(site, site.clock.now)
    for _ in range(2):
        await server.waker.check()
    text = alerts(site)[-1]["content"]
    assert text.startswith("⚠ **waker config missing:**")
    assert "\n\n✅ **waker back** at " in text and "for the rows its config still names" in text
    assert [r["state"] for r in records(site)] == [DOWN, MISSING]


async def test_no_back_when_the_config_is_lost_as_the_waker_recovers(site, server):
    """Codex on #1215 (19:36Z, 1): from `missing+down`, within one check the waker writes a
    fresh `ready_at` and the config is lost: no "back" for rows the config no longer names."""
    await both_alerted(site, server)
    status(site, site.clock.now)  # recovered...
    unconfigured(site)  # ...and the config lost, before the next check
    await server.waker.check()
    assert len(alerts(site)) == 1 and [r["state"] for r in records(site)] == [wakerdown.BOTH]


async def test_a_missing_alert_after_down_keeps_the_down_until_the_waker_says(site, server):
    """Codex on #1215 (19:36Z, 2): down for bob, then a config written again naming bob alone,
    with no status entry, while alice's waker is on in the record: the missing alert records
    both, so that bob's heartbeat afterwards says his rows wake, once."""
    await server.audit(**waker_end(True, ["bob"]))
    status(site, site.clock.now - DOWN_AFTER - 60)
    await server.waker.check()
    await server.audit(**waker_end(False, ["bob"]))
    await server.audit(**waker_end(True, ["alice"]))
    no_status(site)
    opt_in(site, OPT_IN, site.clock.now)  # bob alone, its write in a start's grace
    for _ in range(2):
        await server.waker.check()
    assert alerts(site)[-1]["content"] == wakerdown.missing_text("harvard-2026")
    assert [r["state"] for r in records(site)] == [DOWN, wakerdown.BOTH]
    status(site, site.clock.now)  # bob's waker serves
    await server.waker.check()
    assert alerts(site)[-1]["content"].startswith("✅ **waker back** at ")
    assert [r["state"] for r in records(site)] == [DOWN, wakerdown.BOTH, MISSING]
    await server.waker.check()
    assert len(alerts(site)) == 3  # once


async def test_a_missing_row_that_leaves_the_record_is_no_config_back(site, server):
    """Codex on #1215 (19:36Z, 3): from `missing+down`, `!waker off alice` takes the missing
    row out of the record, the config unchanged: the waker is still down, and the post says
    that no row is missing any more, never that the config is back."""
    await both_alerted(site, server)
    await server.audit(**waker_end(False, ["alice"]))
    await server.waker.check()
    text = alerts(site)[-1]["content"]
    assert text.startswith("⚠ **waker still down since ") and "config back" not in text
    assert "no row of harvard-2026 with the waker on is missing from its config" in text
    assert [r["state"] for r in records(site)] == [wakerdown.BOTH, DOWN]
