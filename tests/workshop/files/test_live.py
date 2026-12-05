"""Live share links on the file server (#1109): `/<repo>/live/<token>/…` redirects to the share
that GitHub's `refs/zab/live/<NAME>/<token>` names, as the server's own copy has it; a move is
taken at the new share's first open (#1112), a revocation at its recheck. Real git and HTTP to
local bare repositories, GitHub's API faked, through `test_shares`' site; offline, no
credentials."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from contextlib import closing
from http.client import HTTPConnection

import pytest
from test_shares import LISTING, ORG, Site, git, later, path_of, repo, server

from zab.tools import share as client

pytestmark = pytest.mark.integration

TOKEN = "abcdabcdabcdabcdabcdabcdabcdabcd"  # noqa: S105 - a test token, low entropy for the export scan
OTHER = "fedcba9876543210fedcba9876543210"


@pytest.fixture
def site(tmp_path):
    site = Site(tmp_path)
    yield site
    site.close()


def fetch(site, path, method="GET"):
    """(status, headers, body) of one request."""
    with closing(HTTPConnection(*site.http.server_address, timeout=10)) as conn:
        conn.request(method, path)
        response = conn.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders() if k.lower() != "date"}
        return response.status, headers, response.read()


def point(site, name, sha, label="dash", token=TOKEN):
    """`zab share --live`'s second push: the live ref, at a share already pushed."""
    git(
        site.remotes / f"{name}.git", "update-ref", f"refs/zab/live/{label}/{token}", sha
    )  # fmt: skip


def held(store, sha) -> bool:
    """Whether the store has the commit's object at all, reachable or not."""
    found = subprocess.run(  # noqa: S603
        ["/usr/bin/git", "-C", str(store), "cat-file", "-e", sha], capture_output=True
    )
    return found.returncode == 0


def recheck(site, token=TOKEN, name="alice"):
    """`POST /_zab/recheck/<name>/live/<token>`, past its per-token limits."""
    later(site.store)
    return site.request(f"/_zab/recheck/{name}/live/{token}", "POST")


def where(site, token=TOKEN, name="alice", path="a.txt"):
    """Where the live link redirects."""
    return fetch(site, f"/{name}/live/{token}/{path}")[1].get("location")


def live(site, files, ref, label="dash", token=TOKEN, name="alice"):
    """A share pushed, the live ref moved to it, the share opened, which moves the link (#1112),
    and the recheck asked: as `zab share --live` does. The share's commit."""
    sha = site.share(name, files, ref=ref)
    point(site, name, sha, label, token)
    assert site.request(f"/{name}/{sha}/")[0] == 200
    assert recheck(site, token, name) == (200, b"live\n")
    return sha


def test_a_live_link_redirects_to_its_share_and_is_never_cached(site):
    sha = live(site, {"site/index.html": "<h1>v1</h1>", "site/a.png": "png"}, "live.dash.1")
    status, headers, body = fetch(site, f"/alice/live/{TOKEN}/site/index.html?raw=1&x=%0d")
    assert (status, body) == (302, b"")
    assert headers["location"] == f"/alice/{sha}/site/index.html"  # the query dropped
    assert headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in headers
    assert fetch(site, f"/alice/live/{TOKEN}/site/", "HEAD")[1]["location"] == f"/alice/{sha}/site/"
    assert fetch(site, f"/alice/live/{TOKEN}")[1]["location"] == f"/alice/{sha}/"
    # the target keeps its immutable caching
    status, headers, body = fetch(site, f"/alice/{sha}/site/a.png")
    assert (status, body) == (200, b"png") and "immutable" in headers["cache-control"]
    store = site.store.shares / "alice.git"
    assert site.store.live_store(store) == {TOKEN: sha}
    assert site.store.recorded(store, server.SHARE_NAMES)[TOKEN] == "dash"
    assert site.store.share_ids(store)[TOKEN] == 1


def test_unknown_and_revoked_tokens_are_the_same_plain_404_and_fetch_nothing(site, caplog):
    live(site, {"a.txt": "one"}, "live.dash.1")
    git(site.remotes / "alice.git", "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    assert recheck(site) == (200, b"revoked\n")
    calls, fetched = len(site.api.calls), dict(site.store.last_fetch)
    revoked = fetch(site, f"/alice/live/{TOKEN}/a.txt")
    for path in (f"/alice/live/{OTHER}/a.txt", f"/bob/live/{TOKEN}/a.txt", "/nobody/live/x/"):
        assert fetch(site, path) == revoked
    assert revoked[0] == 404 and revoked[2] == b"Not found\n"
    assert len(site.api.calls) == calls and site.store.last_fetch == fetched  # nothing asked
    assert TOKEN not in caplog.text and OTHER not in caplog.text  # never logged


def test_a_move_is_taken_at_the_new_shares_first_open_and_the_version_before_stays(site):
    """#1112: the owner's open of the new share moves the link, with no recheck; opening a
    version the store holds already, as anyone with the link can, fetches and moves nothing."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    fetched = dict(site.store.last_fetch)
    assert site.request(f"/alice/{first}/a.txt") == (200, b"one")  # a holder's: no fetch
    assert site.store.last_fetch == fetched
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{first}/a.txt"
    assert site.request(f"/alice/{second}/a.txt") == (200, b"two")  # the owner's first open
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{second}/a.txt"
    assert recheck(site) == (200, b"live\n")  # it confirms, and moves nothing
    assert site.request(f"/alice/{first}/a.txt") == (200, b"one")  # until it is revoked


def test_every_link_of_the_share_moves_at_its_open_with_one_lookup(site):
    """Two first runs racing on a name made two tokens; a later run points both at its share
    (`zab share --live`), and its open moves both, with one lookup of the repository."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    live(site, {"a.txt": "one, the other run's"}, "live.dash.1b", token=OTHER)
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    point(site, "alice", second, token=OTHER)
    calls = len(site.api.calls)
    assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    assert site.api.calls[calls:] == [path_of("alice")]
    for token in (TOKEN, OTHER):
        where = fetch(site, f"/alice/live/{token}/a.txt")[1]["location"]
        assert where == f"/alice/{second}/a.txt"


def test_the_hourly_check_moves_and_revokes_too(site):
    live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    assert site.store.check_all_shares(site.api) == {}
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{second}/a.txt"
    git(site.remotes / "alice.git", "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    assert site.store.check_all_shares(site.api) == {"alice": [TOKEN]}
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[0] == 404


def test_a_revocation_takes_the_link_and_its_shares_at_once_and_for_good(site, caplog):
    """`zab share --revoke NAME` deletes the live ref and the shares made under it, then asks
    one recheck, which checks every share of the repository."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = live(site, {"a.txt": "two"}, "live.dash.2")
    remote = site.remotes / "alice.git"
    for ref in (
        f"refs/zab/live/dash/{TOKEN}",
        "refs/zab/shares/live.dash.1",
        "refs/zab/shares/live.dash.2",
    ):
        git(remote, "update-ref", "-d", ref)
    assert recheck(site) == (200, b"revoked\n")
    for path in (f"/alice/live/{TOKEN}/a.txt", f"/alice/{first}/a.txt", f"/alice/{second}/a.txt"):
        assert site.request(path)[0] == 404
    store = site.store.shares / "alice.git"
    assert {TOKEN, first, second} <= site.store.revoked(store)
    # pruned, the newest too, which the live ref still reached when its share was revoked
    assert not held(store, first) and not held(store, second)  # Codex round 2 on #1110
    assert TOKEN not in caplog.text
    # its ref pushed back (a stale copy): never taken again
    point(site, "alice", second)
    assert recheck(site)[0] == 404
    assert site.store.check_all_shares(site.api) == {}
    assert site.request(f"/alice/live/{TOKEN}/a.txt")[0] == 404


def test_a_live_link_survives_a_restart_and_its_repository(site, tmp_path):
    sha = live(site, {"a.txt": "one"}, "live.dash.1")
    site.close()
    again = server.Store(
        tmp_path / "cache", shares=tmp_path / "state" / "shares", org=ORG,
        test_remotes=site.remotes.parent,
    )  # fmt: skip
    again.api = lambda: site.api
    site.store, site.http = again, server.Server(("127.0.0.1", 0), again)
    site.thread = threading.Thread(target=site.http.serve_forever, args=(0.01,), daemon=True)
    site.thread.start()
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{sha}/a.txt"
    shutil.rmtree(site.remotes / "alice.git")  # deleted on "GitHub"
    site.api.answers[path_of("alice")] = (404, None)
    site.api.answers["/repositories/1"] = (404, None)
    site.api.answers[LISTING] = (200, [{"name": "bob", "private": True}])
    assert site.store.check(site.api)["removed"] == ["alice"]
    assert site.store.check_all_shares(site.api) == {}  # a gone repository revokes nothing
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{sha}/a.txt"
    assert site.request(f"/alice/{sha}/a.txt") == (200, b"one")


def test_the_recheck_of_a_token_nobody_holds_asks_nothing_and_is_limited(site):
    calls = len(site.api.calls)
    assert site.request(f"/_zab/recheck/alice/live/{OTHER}", "POST")[0] == 404
    assert site.request("/_zab/recheck/alice/live/not-a-token", "POST")[0] == 400  # the probe
    assert site.request(f"/_zab/recheck/alice/live/{OTHER}/x", "POST")[0] == 404
    assert len(site.api.calls) == calls and not (site.store.cache / "alice.git").exists()
    live(site, {"a.txt": "one"}, "live.dash.1")
    assert site.request(f"/_zab/recheck/alice/live/{TOKEN}", "POST")[0] == 503  # 10 s each


def test_a_live_ref_at_a_commit_that_is_no_share_is_never_followed(site):
    turn = site.turns["alice"]
    point(site, "alice", turn)
    assert site.request(f"/alice/{turn}/note.txt")[0] == 200  # the mirror has the ref now
    assert recheck(site)[0] == 404
    assert site.request(f"/alice/live/{TOKEN}/note.txt")[0] == 404


@pytest.mark.parametrize("target", ["theirs", "an earlier share"])
def test_a_new_repository_under_the_name_cant_move_a_kept_link(site, target):
    """A link is its repository's: one made again under the name, whose ref someone who had
    the link pushes, doesn't move it; not to a share of their own, nor (Codex round 1 on #1110)
    to an earlier share of the deleted repository that the store keeps, whose recorded ID is
    the link's: the repository under the name now is looked up every time."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    sha = live(site, {"a.txt": "kept"}, "live.dash.2")
    shutil.rmtree(site.remotes / "alice.git")
    git(site.remotes, "init", "-q", "--bare", "alice.git")
    site.api.answers[path_of("alice")] = repo("alice", 7)
    site.api.answers["/repositories/1"] = (404, None)
    site.api.answers["/repositories/7"] = repo("alice", 7)
    if target == "theirs":  # the link's ref pushed with their own, then their share opened
        other = site.share("alice", {"a.txt": "theirs"}, ref="live.dash.9")
        point(site, "alice", other, token=OTHER)
        point(site, "alice", other)
        assert site.request(f"/alice/{other}/a.txt") == (200, b"theirs")
        assert recheck(site, OTHER) == (200, b"live\n")  # their own link, theirs to move
    else:  # the earlier share's commit, pushed again as a share and as the live ref
        work, remote = site.tmp / "share-alice-live.dash.1", str(site.remotes / "alice.git")
        git(work, "push", "-q", remote, "HEAD:refs/zab/shares/again")
        point(site, "alice", first)
    site.store.last_fetch.clear()
    assert recheck(site) == (200, b"kept\n")
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{sha}/a.txt"
    assert site.store.check_all_shares(site.api) == {}  # the hourly check doesn't either
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{sha}/a.txt"


@pytest.mark.parametrize("answer", [(503, None), TimeoutError()])
def test_a_move_that_cant_be_taken_now_is_a_503(site, answer):
    """Codex round 1 on #1110, now at the share's open (#1112): an open whose move can't read
    the repository's ID now answers 503, which `zab share --live` retries, and takes nothing,
    so that the retry, which fetches again, moves the link; never a quiet 200 with the link
    left behind."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    site.api.answers[path_of("alice")] = answer
    assert site.request(f"/alice/{second}/a.txt")[0] == 503
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{first}/a.txt"
    assert recheck(site) == (200, b"kept\n")  # where it was; the recheck moves nothing
    site.api.answers[path_of("alice")] = repo("alice", 1)
    assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{second}/a.txt"


def test_the_deployers_list_and_unshare_of_a_live_link(site, capsys, monkeypatch):
    logged = []
    monkeypatch.setattr(server, "journal", logged.append)
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = live(site, {"a.txt": "two"}, "live.dash.2")
    kept = site.share("alice", {"b.txt": "other"}, ref="20261121-120000-0a1b2c3d")
    assert site.request(f"/alice/{kept}/b.txt")[0] == 200
    args = ["--cache", str(site.store.cache), "--shares", str(site.store.shares)]
    assert server.main([*args, "shares", "alice"]) == 0
    out = capsys.readouterr().out
    assert f"alice\tdash\tlive\t/alice/live/{TOKEN}/\t/alice/{second}/\n" in out
    assert server.main([*args, "unshare", "alice", "dash"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("revoked live link dash of alice\n") and out.count("revoked") == 3
    assert logged[0] == "unshare: revoked live link dash of alice"
    assert not any(TOKEN in line for line in logged)
    for path in (f"/alice/live/{TOKEN}/a.txt", f"/alice/{first}/a.txt", f"/alice/{second}/a.txt"):
        assert site.request(path)[0] == 404
    assert site.request(f"/alice/{kept}/b.txt")[0] == 200  # another share stays
    # by its link too
    live(site, {"a.txt": "three"}, "live.other.1", label="other", token=OTHER)
    link = f"https://files.example/alice/live/{OTHER}/a.txt"
    assert server.main([*args, "unshare", "alice", link]) == 0
    assert site.request(f"/alice/live/{OTHER}/a.txt")[0] == 404


def test_git_errors_never_carry_a_token():
    error = server.GitError(1, f"error: cannot lock ref 'refs/zab/live/dash/{TOKEN}'".encode())
    assert TOKEN not in error.detail


def test_a_link_that_moves_off_a_revoked_share_prunes_it(site):
    """Codex round 2 on #1110: a share revoked while a live link still names it stays on disk
    (the link reaches it, and redirects nowhere: 404) until the link moves, which prunes it."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    git(site.remotes / "alice.git", "update-ref", "-d", "refs/zab/shares/live.dash.1")
    assert site.store.check_all_shares(site.api) == {"alice": [first]}
    assert site.request(f"/alice/live/{TOKEN}/a.txt")[0] == 404
    store = site.store.shares / "alice.git"
    assert held(store, first)  # the link still reaches it
    second = live(site, {"a.txt": "two"}, "live.dash.2")
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == f"/alice/{second}/a.txt"
    assert not held(store, first)


def test_a_first_run_whose_move_failed_is_taken_at_its_recheck_or_the_hourly_check(
    site, monkeypatch
):
    """The review of #1110 (F1): a new link's token is only in the mirror until it is taken.
    Here each share was taken at its open without the link, as an older server took it, or as
    a move cut after the share's adoption leaves it. A recheck finishes the move (Codex round 2
    on #1282), where it said `kept`, which was already no revocation's 404 (#1227); a link
    whose recheck nobody asks, the hourly check takes, as it takes any link of the mirror."""
    shas = {}
    for token, label in ((TOKEN, "dash"), (OTHER, "other")):
        shas[token] = site.share("alice", {"a.txt": label}, ref=f"live.{label}.1")
        point(site, "alice", shas[token], label=label, token=token)
        with monkeypatch.context() as older:
            older.setattr(site.store, "move_live", lambda *args: None)
            assert site.request(f"/alice/{shas[token]}/a.txt")[0] == 200
        assert site.request(f"/alice/live/{token}/a.txt")[0] == 404
    assert recheck(site) == (200, b"live\n")
    assert where(site) == f"/alice/{shas[TOKEN]}/a.txt"
    assert site.request(f"/alice/live/{OTHER}/a.txt")[0] == 404
    assert site.store.check_all_shares(site.api) == {}
    assert where(site, OTHER) == f"/alice/{shas[OTHER]}/a.txt"


def flood(site, times=60):
    """Someone holding the link asks its recheck `times` times, each past the token's 10
    seconds: far past what an hour of the old limits allowed (4 moves a minute and 30 rechecks
    a repository): each a 200, with no API call and nothing of the rechecks' budget spent."""
    calls = len(site.api.calls)
    for _ in range(times):
        site.store.looked.clear()  # 10 seconds later
        status, body = site.request(f"/_zab/recheck/alice/live/{TOKEN}", "POST")
        assert status == 200 and body in (b"live\n", b"kept\n")
    assert len(site.api.calls) == calls
    assert not site.store.recheck_times and not site.store.recheck_repo_times.get("alice")


def test_a_link_holders_flood_never_delays_its_owners_update_or_revocation(site):
    """#1112's criterion 2: a holder of the link asking its recheck every 10 seconds kept the
    repository's moves spent (4 a minute), so the owner's update waited up to the hourly check,
    and spent its 30 revocations an hour. Now a move needs no recheck, and a recheck while the
    ref is on GitHub spends nothing: the owner's update and revocation take effect at once.
    The owner's run confirms its move through the client's own `follows`, the token's 10
    seconds taken by the holder's last recheck (the review of #1213, B1)."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    flood(site)  # its last recheck holds the token's slot: `looked` as it leaves it
    started = time.monotonic()
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")  # `zab share --live`
    point(site, "alice", second)
    base = "http://{}:{}".format(*site.http.server_address)
    assert client.http_status("HEAD", f"{base}/alice/{second}/a.txt", timeout=10) == 200
    rechecks = f"{base}/_zab/recheck/alice/live/{TOKEN}"
    assert client.http_status("POST", rechecks, timeout=10) == 503  # the holder's slot
    fixed = f"{base}/alice/live/{TOKEN}/a.txt"
    followed = client.follows(client.http_status, client.http_location, rechecks, fixed, second)
    assert followed == ("", False)
    assert time.monotonic() - started < 10  # seconds, not the hourly check's hour
    flood(site)
    started = time.monotonic()
    remote = site.remotes / "alice.git"  # `zab share --revoke dash`
    for ref in (f"refs/zab/live/dash/{TOKEN}", "refs/zab/shares/live.dash.1",
                "refs/zab/shares/live.dash.2"):  # fmt: skip
        git(remote, "update-ref", "-d", ref)
    assert recheck(site) == (200, b"revoked\n")
    for path in (f"/alice/live/{TOKEN}/a.txt", f"/alice/{first}/a.txt", f"/alice/{second}/a.txt"):
        assert site.request(path)[0] == 404
    assert time.monotonic() - started < 10
    # and the flood goes on, answered 404, asking nothing
    calls = len(site.api.calls)
    assert site.request(f"/_zab/recheck/alice/live/{TOKEN}", "POST")[0] == 404
    assert len(site.api.calls) == calls


def test_a_move_spends_no_limit_and_a_revocation_only_its_repositorys(site, monkeypatch):
    """A move takes no recheck, so no limit of theirs holds it; a revocation spends the
    revocations' budget (#1219), and no repository more than `REVOCATIONS_PER_REPO_HOUR` of it
    (the review of #1110)."""
    for limit in ("RECHECKS_PER_HOUR", "REVOCATIONS_PER_HOUR", "LOOKS_PER_HOUR"):
        monkeypatch.setattr(server, limit, 0)
    first = site.share("alice", {"a.txt": "one"}, ref="live.dash.1")
    point(site, "alice", first)
    assert site.request(f"/alice/{first}/a.txt") == (200, b"one")
    assert where(site) == f"/alice/{first}/a.txt"
    assert recheck(site)[0] == 503  # the looks' limit: the recheck asks nothing
    monkeypatch.setattr(server, "LOOKS_PER_HOUR", 3600)
    other = live(site, {"b.txt": "bob's"}, "live.dash.1", token=OTHER, name="bob")
    git(site.remotes / "alice.git", "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    assert recheck(site)[0] == 503  # a revocation, none of its budget left
    assert where(site) == f"/alice/{first}/a.txt"
    monkeypatch.setattr(server, "REVOCATIONS_PER_HOUR", 120)
    monkeypatch.setattr(server, "REVOCATIONS_PER_REPO_HOUR", 1)
    assert recheck(site) == (200, b"revoked\n")
    git(site.remotes / "alice.git", "update-ref", "-d", "refs/zab/shares/live.dash.1")
    git(site.remotes / "bob.git", "update-ref", "-d", "refs/zab/shares/live.dash.1")
    later(site.store)
    assert site.request(f"/_zab/recheck/alice/{first}", "POST")[0] == 503  # alice's hour spent
    assert site.request(f"/_zab/recheck/bob/{other}", "POST") == (200, b"revoked\n")


def test_one_repositorys_failure_never_stops_the_hourly_check_of_the_others(
    site, monkeypatch, caplog
):
    """The review of #1110 (F3): an error in one repository's live links is logged, by its type
    alone, and the check goes on."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    live(site, {"b.txt": "one"}, "live.dash.1", token=OTHER, name="bob")
    second = site.share("bob", {"b.txt": "two"}, ref="live.dash.2")
    point(site, "bob", second, token=OTHER)
    real = site.store.take_live

    def broken(name, token, **kw):
        if name == "alice":
            raise server.GitError(128, f"fatal: bad ref refs/zab/live/dash/{TOKEN}".encode())
        return real(name, token, **kw)

    monkeypatch.setattr(site.store, "take_live", broken)
    site.store.check_all_shares(site.api)
    assert fetch(site, f"/bob/live/{OTHER}/b.txt")[1]["location"] == f"/bob/{second}/b.txt"
    assert "live check failed repo=alice: GitError" in caplog.text
    assert TOKEN not in caplog.text


def test_a_recheck_whose_refs_cant_be_listed_checks_as_for_a_gone_ref(site, monkeypatch):
    """A renamed repository's refs can't be listed under its old name (the server's git doesn't
    follow GitHub's redirect): the recheck then checks the shares by their repository's ID, on
    the rechecks' budget, as before #1112, and a ref still there is kept."""
    live(site, {"a.txt": "one"}, "live.dash.1")

    def unlisted(name):
        raise server.GitError(128, b"fatal: repository not found")

    monkeypatch.setattr(site.store, "remote_shares", unlisted)
    site.store.looked.clear()  # past the token's 10 seconds
    calls = len(site.api.calls)
    with pytest.raises(server.FetchBusy):  # check_shares can't list them either: GitHub didn't say
        site.store.recheck_live("alice", TOKEN)
    assert site.api.calls[calls:] == ["/repositories/1"]
    assert len(site.store.recheck_times) == 1  # the rechecks' budget, not the looks' alone


def drop_ids(site, *keys):
    """The store's ID file without `keys`, as an older release's rollback leaves a token's."""
    store = site.store.shares / "alice.git"
    ids = site.store.recorded(store, server.SHARE_IDS)
    text = "".join(f"{k} {v}\n" for k, v in sorted(ids.items()) if k not in keys)
    (store / server.SHARE_IDS).write_text(text, encoding="ascii")


@pytest.mark.parametrize("target_id", [True, False])
def test_a_held_link_without_its_id_moves_only_within_its_repository(site, target_id):
    """Codex round 2 after the review of #1110: a held link whose ID a rollback dropped takes
    its current share's ID as its own, never the repository's under the name now; with neither
    it doesn't move. A new repository under the name, with the token, can't move it."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    drop_ids(site, TOKEN, *([] if target_id else [first]))
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    assert site.request(f"/alice/{second}/a.txt")[0] == 200
    assert recheck(site) == ((200, b"live\n") if target_id else (200, b"kept\n"))
    where = fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"]
    assert where == f"/alice/{second if target_id else first}/a.txt"
    # the repository replaced; the token's ID dropped again
    drop_ids(site, TOKEN)
    shutil.rmtree(site.remotes / "alice.git")
    git(site.remotes, "init", "-q", "--bare", "alice.git")
    site.api.answers[path_of("alice")] = repo("alice", 7)
    site.api.answers["/repositories/1"] = (404, None)
    site.api.answers["/repositories/7"] = repo("alice", 7)
    theirs = live(site, {"a.txt": "theirs"}, "live.dash.9", token=OTHER)
    point(site, "alice", theirs)
    assert recheck(site) == (200, b"kept\n")
    assert fetch(site, f"/alice/live/{TOKEN}/a.txt")[1]["location"] == where


def test_a_held_link_without_its_id_is_still_revoked(site):
    """Codex round 3 after the review of #1110: `check_shares` grouped links by their own ID
    alone, so a link whose ID a rollback dropped was never revoked; it takes its share's."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    drop_ids(site, TOKEN)
    git(site.remotes / "alice.git", "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    assert recheck(site) == (200, b"revoked\n")
    assert site.request(f"/alice/live/{TOKEN}/a.txt")[0] == 404


def test_a_held_link_whose_repository_cant_be_told_is_a_503_not_kept(site):
    """Codex round 3 on #1280: a link whose ID and whose share's ID a rollback both dropped
    names no repository to check. Its recheck answered `kept` after checking nothing, which
    `zab share --revoke` takes for a sweep done, so it asks no share's recheck; it is a 503, and
    the shares' own rechecks then revoke them."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    drop_ids(site, TOKEN, first)
    remote = site.remotes / "alice.git"
    for ref in (f"refs/zab/live/dash/{TOKEN}", "refs/zab/shares/live.dash.1"):
        git(remote, "update-ref", "-d", ref)
    assert recheck(site)[0] == 503


def test_a_sweep_prunes_once_for_every_version_it_revokes(site, monkeypatch):
    """Codex round 3 on #1280: a share's recheck now takes every version whose ref is gone, and
    revoked each with a gc of its own, each version served until its turn; one gc follows them
    all."""
    versions = [live(site, {"a.txt": str(n)}, f"live.dash.{n}") for n in range(3)]
    remote = site.remotes / "alice.git"
    git(remote, "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    for n in range(3):
        git(remote, "update-ref", "-d", f"refs/zab/shares/live.dash.{n}")
    real, gcs = site.store.git, []

    def counted(repo, *args, **kw):
        gcs.extend(args[:1] if args[:1] == ("gc",) else ())
        return real(repo, *args, **kw)

    monkeypatch.setattr(site.store, "git", counted)
    later(site.store)
    assert site.request(f"/_zab/recheck/alice/{versions[0]}", "POST") == (200, b"revoked\n")
    assert gcs == ["gc"]
    for sha in versions:
        assert site.request(f"/alice/{sha}/a.txt")[0] == 404
    assert site.request(f"/alice/live/{TOKEN}/a.txt")[0] == 404


def test_a_move_cut_between_the_share_and_a_link_is_finished_at_its_recheck(site, monkeypatch):
    """#1219, item 2: an opening's move took the share and the first link, then failed before
    the second link's ref (a lock, a restart). Its retried opening serves the share it holds,
    with no move, so the next recheck, anyone's, finishes it, on the rechecks' budget: spent,
    it is a 503 that moves nothing."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    other = live(site, {"a.txt": "one, the other run's"}, "live.dash.1b", token=OTHER)
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    point(site, "alice", second, token=OTHER)
    real = site.store.git

    def cut(repo, *args, **kw):
        if args[:2] == ("update-ref", server.LIVE_REFS + OTHER):
            raise server.GitError(1, b"fatal: cannot lock ref")
        return real(repo, *args, **kw)

    with monkeypatch.context() as cutting:
        cutting.setattr(site.store, "git", cut)
        assert site.request(f"/alice/{second}/a.txt")[0] == 404
    assert site.request(f"/alice/{second}/a.txt") == (200, b"two")  # the retry: no move
    assert (where(site), where(site, OTHER)) == (f"/alice/{second}/a.txt", f"/alice/{other}/a.txt")
    monkeypatch.setattr(server, "RECHECKS_PER_HOUR", 0)
    assert recheck(site, OTHER)[0] == 503
    assert where(site, OTHER) == f"/alice/{other}/a.txt"
    monkeypatch.setattr(server, "RECHECKS_PER_HOUR", 120)
    assert recheck(site, OTHER) == (200, b"live\n")
    assert where(site, OTHER) == f"/alice/{second}/a.txt"
    assert recheck(site) == (200, b"live\n")
    assert site.request(f"/alice/{first}/a.txt") == (200, b"one")


def test_a_listing_taken_before_a_newer_move_never_moves_the_link_back(site, monkeypatch):
    """#1219, item 2's race: a recheck lists the refs while a cut move has left the link on v1,
    with GitHub's ref at v2, which the store holds. Before it goes on, the owner pushes v3 and
    opens it, which moves the link to v3. The recheck's finish lists again under the
    repository's gate, by a fresh fetch, so it finds v3 and never moves the link back to v2."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    with monkeypatch.context() as older:  # the move cut: v2 held, the link left on v1
        older.setattr(site.store, "move_live", lambda *args: None)
        assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    real, third = site.store.remote_shares, []

    def listing(name):
        pairs = real(name)  # the ref at v2
        if not third:  # meanwhile, the owner's next run
            third.append(site.share("alice", {"a.txt": "three"}, ref="live.dash.3"))
            point(site, "alice", third[0])
            assert site.request(f"/alice/{third[0]}/a.txt") == (200, b"three")
        return pairs

    monkeypatch.setattr(site.store, "remote_shares", listing)
    assert recheck(site) == (200, b"live\n")
    assert where(site) == f"/alice/{third[0]}/a.txt"


def test_a_finish_that_cant_read_or_write_is_a_503_and_a_restarts_lock_is_swept(site, monkeypatch):
    """Codex rounds 1 and 2 on #1282: a git error while finishing a move, or while reading
    whether to, answered the recheck 404, which `zab share --live` takes for the organizers'
    revocation; it is a 503. And a ref lock that a restart left in the store, which only an
    adoption swept, blocked every finish for good: one older than 35 seconds is swept before
    the link's ref is written."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    with monkeypatch.context() as older:  # the move cut: v2 held, the link left on v1
        older.setattr(site.store, "move_live", lambda *args: None)
        assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    with monkeypatch.context() as unreadable:

        def broken(repo):
            raise server.GitError(128, b"fatal: bad object")

        def unstarted(repo):  # Popen itself, at the service's task limit (Codex round 3)
            raise BlockingIOError(11, "Resource temporarily unavailable")

        for failure in (broken, unstarted):
            unreadable.setattr(site.store, "share_refs", failure)
            assert recheck(site)[0] == 503
    lock = site.store.shares / "alice.git" / "refs" / "zab" / "live" / f"{TOKEN}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("")  # a writer's now, or a restart's within 35 seconds
    assert recheck(site)[0] == 503
    stale = time.time() - 60
    os.utime(lock, (stale, stale))
    assert recheck(site) == (200, b"live\n")
    assert where(site) == f"/alice/{second}/a.txt" and not lock.exists()


def cut_move(site, monkeypatch):
    """v1 live; v2 pushed and pointed at, then opened by a move cut short: the store holds v2,
    the link left on v1. (v1, v2)."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    with monkeypatch.context() as older:
        older.setattr(site.store, "move_live", lambda *args: None)
        assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    return first, second


def test_a_finish_never_targets_a_share_recorded_revoked(site, monkeypatch):
    """Codex round 6 on #1282: a deployer's `unshare` of the share a cut move left recorded it
    revoked, but a stale lock kept its ref. Each recheck tried to finish the move there, spent
    the rechecks' budget, a fetch and a lookup, and `take_live` refused it; now it isn't tried."""
    first, second = cut_move(site, monkeypatch)
    real = site.store.git

    def locked(repo, *args, **kw):
        if args[:2] == ("update-ref", "-d"):
            raise server.GitError(1, b"fatal: cannot lock ref")
        return real(repo, *args, **kw)

    with monkeypatch.context() as stale:
        stale.setattr(site.store, "git", locked)
        assert site.store.unshare("alice", second, "revoked by hand")
    store = site.store.shares / "alice.git"
    assert second in site.store.revoked(store) and second in site.store.share_refs(store)
    calls = len(site.api.calls)
    for _ in range(3):
        assert recheck(site) == (200, b"kept\n")
    assert len(site.api.calls) == calls and not site.store.recheck_times
    assert where(site) == f"/alice/{first}/a.txt"


def test_a_finish_takes_no_share_the_owner_hasnt_opened(site, monkeypatch):
    """`take_live`'s `held_only`: a recheck lists the ref at v2, a share the store holds, and
    goes to finish the move; meanwhile the owner pushes v3 and points the ref there, but hasn't
    opened it. The finish's fresh fetch finds v3, which the store doesn't hold: it takes nothing,
    leaving v3 to the owner's opening, which moves the link."""
    first, _second = cut_move(site, monkeypatch)
    real, third = site.store.remote_shares, []

    def listing(name):
        pairs = real(name)  # the ref at v2
        if not third:  # meanwhile the owner pushes v3, not opened yet
            third.append(site.share("alice", {"a.txt": "three"}, ref="live.dash.3"))
            point(site, "alice", third[0])
        return pairs

    monkeypatch.setattr(site.store, "remote_shares", listing)
    assert recheck(site) == (200, b"kept\n")
    assert where(site) == f"/alice/{first}/a.txt"
    assert third[0] not in site.store.share_refs(site.store.shares / "alice.git")
    assert site.request(f"/alice/{third[0]}/a.txt") == (200, b"three")  # the owner's opening
    assert where(site) == f"/alice/{third[0]}/a.txt"


def test_a_finish_makes_a_mirror_cleared_since_again(site, monkeypatch):
    """Codex round 3 on #1282: a mirror cleared after a cut move left the finish's fetch, which
    needed a mirror, refusing at every recheck, and an opening of the held share makes none. The
    finish fetches as a request does, which makes the mirror again. Round 4: without a mirror,
    a gate nothing pins is dropped by any cleanup, and a request would then make another, so the
    finish pins its gate from its lookup to its release. Round 5: its pin is counted apart,
    taking none of the gate's 8 slots for unknown snapshots, which an owner's opening needs."""
    live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    with monkeypatch.context() as older:  # the move cut: v2 held, the link left on v1
        older.setattr(site.store, "move_live", lambda *args: None)
        assert site.request(f"/alice/{second}/a.txt") == (200, b"two")
    shutil.rmtree(site.store.cache / "alice.git")
    real, pinned = site.store.fetch, []

    def watched(slug, repo, gate=None):
        pinned.append(site.store.gates.get(slug) is gate and (gate.pins, len(gate.pending)))
        return real(slug, repo, gate)

    monkeypatch.setattr(site.store, "fetch", watched)
    assert recheck(site) == (200, b"live\n")
    assert where(site) == f"/alice/{second}/a.txt"
    assert pinned == [(1, 0)] and site.store.gates["alice"].pins == 0  # unpinned after


def test_a_link_put_back_after_a_failed_opening_follows_at_its_recheck(site):
    """#1219, item 1: the server moved the link at an opening whose 200 `zab share --live` never
    saw. The run puts the live ref back where it was and asks the recheck, which moves the link
    back to that version, which the store holds; then it withdraws the share, which the next
    check revokes, the link untouched."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = site.share("alice", {"a.txt": "two"}, ref="live.dash.2")
    point(site, "alice", second)
    assert site.request(f"/alice/{second}/a.txt") == (200, b"two")  # its 200, lost
    point(site, "alice", first)
    assert recheck(site) == (200, b"live\n")
    assert where(site) == f"/alice/{first}/a.txt"
    git(site.remotes / "alice.git", "update-ref", "-d", "refs/zab/shares/live.dash.2")
    assert site.store.check_all_shares(site.api) == {"alice": [second]}
    assert where(site) == f"/alice/{first}/a.txt"


def test_a_first_runs_token_gone_from_github_is_a_404_that_spends_nothing(site, monkeypatch):
    """#1219: a first run whose opening failed deletes its live ref; only the mirror knew the
    token, so there is nothing to revoke, and its recheck spends nothing. While the refs can't
    be listed, such a token is undecided: a 503, never the 404 that `zab share --live` takes for
    the organizers' revocation (Codex round 2 on #1280)."""
    sha = site.share("alice", {"a.txt": "one"}, ref="live.dash.1")
    point(site, "alice", sha)
    with monkeypatch.context() as older:
        older.setattr(site.store, "move_live", lambda *args: None)
        assert site.request(f"/alice/{sha}/a.txt")[0] == 200
    with monkeypatch.context() as unlisted:

        def fails(name):
            raise server.GitError(128, b"fatal: unable to access")

        unlisted.setattr(site.store, "remote_shares", fails)
        assert recheck(site)[0] == 503
    git(site.remotes / "alice.git", "update-ref", "-d", f"refs/zab/live/dash/{TOKEN}")
    calls = len(site.api.calls)
    assert recheck(site)[0] == 404
    assert len(site.api.calls) == calls
    assert not site.store.recheck_times and not site.store.revocation_times


def test_a_holder_spending_the_share_rechecks_never_delays_a_revocation(site, monkeypatch):
    """#1219, item 5: a live link's redirect names its current share, whose recheck anyone with
    the link could ask every 10 seconds, which spent the repository's 30 rechecks an hour, so
    the owner's revocation waited for the hourly check. A share recheck while its ref is on
    GitHub now spends nothing, and a revocation has a budget of its own: with the rechecks'
    spent all the same, the owner's revocations take effect within seconds."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    kept = site.share("alice", {"b.txt": "plain"}, ref="20261205-120000-0a1b2c3d")
    assert site.request(f"/alice/{kept}/b.txt") == (200, b"plain")
    calls = len(site.api.calls)
    for _ in range(60):  # 10 minutes of it, for each share
        later(site.store)
        for sha in (first, kept):
            assert site.request(f"/_zab/recheck/alice/{sha}", "POST") == (200, b"kept\n")
    assert len(site.api.calls) == calls
    assert not site.store.recheck_times and not site.store.revocation_times
    monkeypatch.setattr(server, "RECHECKS_PER_HOUR", 0)  # spent by refs that can't be listed
    started, remote = time.monotonic(), site.remotes / "alice.git"
    for ref in (f"refs/zab/live/dash/{TOKEN}", "refs/zab/shares/live.dash.1"):
        git(remote, "update-ref", "-d", ref)  # `zab share --revoke dash`
    assert recheck(site) == (200, b"revoked\n")
    assert site.request(f"/alice/live/{TOKEN}/a.txt")[0] == 404
    assert site.request(f"/alice/{first}/a.txt")[0] == 404
    git(remote, "update-ref", "-d", "refs/zab/shares/20261205-120000-0a1b2c3d")
    later(site.store)
    assert site.request(f"/_zab/recheck/alice/{kept}", "POST") == (200, b"revoked\n")
    assert site.request(f"/alice/{kept}/b.txt")[0] == 404
    assert time.monotonic() - started < 10


def test_with_the_listings_spent_a_share_recheck_still_stops_the_link(site, monkeypatch):
    """#1219, item 3: links flooded at once can spend the hour's listings, and the live recheck
    then answers 503; `zab share --revoke` goes on to the share rechecks. Each is checked by the
    repository's ID on the rechecks' budget, every share and link of the repository at once, so
    whichever version it asks first stops the link and the others: here the oldest, which a
    client before #1219's asks first (Codex round 1 on #1280)."""
    first = live(site, {"a.txt": "one"}, "live.dash.1")
    second = live(site, {"a.txt": "two"}, "live.dash.2")
    remote = site.remotes / "alice.git"
    for ref in (f"refs/zab/live/dash/{TOKEN}", "refs/zab/shares/live.dash.1",
                "refs/zab/shares/live.dash.2"):  # fmt: skip
        git(remote, "update-ref", "-d", ref)
    monkeypatch.setattr(server, "LOOKS_PER_HOUR", 0)
    assert recheck(site)[0] == 503
    assert site.request(f"/_zab/recheck/alice/{first}", "POST") == (200, b"revoked\n")
    for path in (f"/alice/live/{TOKEN}/a.txt", f"/alice/{first}/a.txt", f"/alice/{second}/a.txt"):
        assert site.request(path)[0] == 404
    assert {TOKEN, first, second} <= site.store.revoked(site.store.shares / "alice.git")
    assert len(site.store.recheck_times) == 1 and not site.store.revocation_times
