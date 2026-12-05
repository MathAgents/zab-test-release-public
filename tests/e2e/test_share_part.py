"""Scenario 9's `zab share --list` (#775), offline: the fixed script finds the topic's worktree
by the shared file and runs the installed zab there, against a fake zab and a fake VM that runs
the command here, so that its code is exercised before a live run."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from e2e import test_scenarios_features as features
from e2e.harness import installed

SHA = "0123456789abcdef0123456789abcdef01234567"
TOKEN = "abcdabcdabcdabcdabcdabcdabcdabcd"  # noqa: S105 - a test token, low entropy for the export scan
LIVE = f"https://files.example.org/zab-test/live/{TOKEN}/dash-1.html"
#: a live link first (#1109), as `zab share --list` prints it, then a share
LISTING = (
    f"live dash · 2026-11-03T12:00:00+00:00 · dash-1.html · {LIVE}\n"
    f"20261103-120000-0a1b2c3d · 2026-11-03T12:00:00+00:00 · shared-1.md · "
    f"https://files.example.org/zab-test/{SHA}/shared-1.md"
)


class Vm:
    """Runs a command here, without the `sudo -u agent` of `as_agent`."""

    def run(self, argv, check=True, timeout=120):
        prefix = features.as_agent()
        assert argv[: len(prefix)] == prefix, argv
        command = argv[len(prefix) :]  # the scenario's fixed script, and the test's paths
        res = subprocess.run(command, capture_output=True, text=True, timeout=30)  # noqa: S603
        return SimpleNamespace(ok=res.returncode == 0, stdout=res.stdout, stderr=res.stderr)


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
    """A checkout with two topic worktrees, and a fake zab that records where it ran and with
    what, then prints `LISTING` (or fails, given `$FAIL` in its directory)."""
    repo = tmp_path / "zab-test"
    for tree in ("e2e-9-other-1a2b3c", "e2e-9-share-4d5e6f"):
        (repo / ".zab" / "worktrees" / tree).mkdir(parents=True)
    zab = tmp_path / "zab"
    zab.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$PWD" "$*" > "{tmp_path}/ran"\n'
        f'if [ -e "{tmp_path}/FAIL" ]; then echo "zab share: no" >&2; exit 2; fi\n'
        f"echo '{LISTING}'\n"
    )
    zab.chmod(0o755)
    monkeypatch.setattr(features, "ZAB", str(zab))
    monkeypatch.setattr(features, "work", lambda rig: str(repo))
    return repo


def ran(checkout: Path) -> list[str]:
    return (checkout.parent / "ran").read_text().splitlines()


def test_the_listing_runs_in_the_worktree_that_holds_the_file(checkout):
    tree = checkout / ".zab" / "worktrees" / "e2e-9-share-4d5e6f"
    (tree / "shared-1.md").write_text("SHARED-1\n")
    assert features.shares_listed(Vm(), SimpleNamespace(), "shared-1.md") == {SHA: "shared-1.md"}
    assert ran(checkout) == [str(tree), "share --list"]


def test_the_listing_runs_in_the_checkout_that_holds_the_file(checkout):
    """A topic in shared mode works in the checkout itself."""
    (checkout / "shared-1.md").write_text("SHARED-1\n")
    assert features.shares_listed(Vm(), SimpleNamespace(), "shared-1.md") == {SHA: "shared-1.md"}
    assert ran(checkout) == [str(checkout), "share --list"]


def test_no_file_or_a_failed_listing_fails_the_scenario(checkout):
    with pytest.raises(AssertionError, match="neither the checkout nor a worktree"):
        features.shares_listed(Vm(), SimpleNamespace(), "shared-1.md")
    (checkout / "shared-1.md").write_text("SHARED-1\n")
    (checkout.parent / "FAIL").write_text("")
    with pytest.raises(AssertionError, match="zab share --list failed: zab share: no"):
        features.shares_listed(Vm(), SimpleNamespace(), "shared-1.md")


def test_the_live_links_are_read_from_the_same_listing(checkout):
    """#1109's part of scenario 9 reads the live links where the topic made the page."""
    tree = checkout / ".zab" / "worktrees" / "e2e-9-share-4d5e6f"
    (tree / "dash-1.html").write_text("VERSION-1\n")
    assert features.lives_listed(Vm(), SimpleNamespace(), "dash-1.html") == {"dash": LIVE}
    assert ran(checkout) == [str(tree), "share --list"]


BASE = "https://files.example.org"
SNAPSHOT = f"{BASE}/zab-test/{SHA}/dash-1.html"


@pytest.mark.parametrize(
    ("content", "passes"),
    [
        (f"I made [dash-1.html]({LIVE}), a live link to dash-1.html.", True),
        (f"Your live link: [dash-1.html](<{LIVE}>).", True),  # renders as a link in Zulip too
        (f"I created [dash-1.html]({SNAPSHOT}) and shared it: [dash-1.html]({LIVE})", False),
        (f"I created dash-1.html and shared it:\n\n**{LIVE}**", False),  # Dec 4's: no link
        (f"`[dash-1.html]({LIVE})`, and [dash-1.html]({SNAPSHOT})", False),  # code isn't a link
        # Codex round 2 on #1192: the bold URL first is no link; the snapshot is the first one
        (f"**{LIVE}** [repository copy]({SNAPSHOT}) [dash-1.html]({LIVE})", False),
        (f"Your live link: {LIVE} (or [dash-1.html]({LIVE}))", False),  # linked, but no markdown
        # #1199: a markdown link needs its whole label, its `[` not escaped; the URL after `(`
        # is still one Zulip links, but bare
        (f"Dashboard]({LIVE}) [repository copy]({SNAPSHOT})", False),
        (f"\\[dash-1.html]({LIVE})", False),
        (f"[dash\\[1\\].html]({LIVE}), your live link", True),  # escaped brackets in the label
        # #1199: Zulip links a URL right after a non-ASCII character
        (f"Snapshot→{SNAPSHOT} then [dash-1.html]({LIVE})", False),
        (f"Live→[dash-1.html]({LIVE})", True),
        # Codex on #1216: Zulip keeps a URL inside a link's label as text
        (f"[Dashboard →{BASE}/old copy]({LIVE})", True),
        (f"[Dashboard, not {SNAPSHOT}]({LIVE})", True),
        (f"![dash-1.html]({LIVE})", False),  # an image Zulip drops: its URL linked, but bare
        # Codex round 2 on #1216: a label stays in one paragraph, and any link's label is masked
        (f"[Previous version: {SNAPSHOT}\n\nDashboard]({LIVE})", False),
        (f"[Dashboard,\nnot {SNAPSHOT}]({LIVE})", True),  # one paragraph: one link
        (f"[See →{SNAPSHOT} here](http://example.org) [dash-1.html]({LIVE})", True),
    ],
)  # fmt: skip
def test_the_live_link_must_be_the_answers_first_link_to_click(content, passes):
    """#1180: scenario 9's check of the answer: the live link, as a markdown link, is its first
    link to the file server; one in a code span counts as text, as Zulip shows it."""
    if passes:
        features.clickable(content, BASE, LIVE)
    else:
        with pytest.raises(AssertionError):
            features.clickable(content, BASE, LIVE)


def test_the_live_links_check_runs_where_the_instructions_ask_for_it():
    """Codex on #1192: the check runs only where the installed instructions have #1180's
    bullet; a VM of an earlier release still runs the rest of the scenario."""
    shipped = (Path(features.__file__).resolve().parents[2] / "workshop" / "ami" / "files"
               / "agent-instructions.md").read_text()  # fmt: skip
    before = re.sub(r"^- In an answer that gives a share link.*?(?=^- )", "", shipped,
                    flags=re.S | re.M)  # fmt: skip
    assert before != shipped and installed.SHARE_LINK_CLICKED.search(shipped)
    assert not installed.SHARE_LINK_CLICKED.search(before)
