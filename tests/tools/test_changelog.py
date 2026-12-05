"""`tools/changelog.py`: the CHANGELOG's fragments, checked, shown and assembled (#1274)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

spec = spec_from_file_location("changelog_tool", Path(__file__).parents[2] / "tools/changelog.py")
cl = module_from_spec(spec)
spec.loader.exec_module(cl)

BRIDGE = "The bridge, on the participants' VMs and your own machines"
CHANGELOG = """# Changelog

## Unreleased

**Docs**

- An older docs entry.

**The admin server**

- An admin entry, wrapped
  as CHANGELOG wraps it.

**Docs**

- A second docs entry, under a heading given twice.

## 0.2.26

**Changes since 0.2.25**

**Docs**

- Shipped.
"""

ASSEMBLED = """# Changelog

## 0.2.27

**Changes since 0.2.26**

**The admin server**

- An admin entry, wrapped
  as CHANGELOG wraps it.

**The bridge, on the participants' VMs and your own machines**

- A bridge entry, with a hard break:\x20\x20
  kept, as written.

**Docs**

- An older docs entry.
- A second docs entry, under a heading given twice.
- A fragment's docs entry.
- A later docs entry.

**Tests and CI**

- A test entry, wrapped
  and kept.

## 0.2.26

**Changes since 0.2.25**

**Docs**

- Shipped.
"""


def tree(tmp_path: Path, changelog: str = CHANGELOG, **frags: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "CHANGELOG.md").write_text(changelog)
    (tmp_path / "changelog.d").mkdir()
    (tmp_path / "changelog.d/README.md").write_text("Not a fragment.\n")
    for name, text in frags.items():
        (tmp_path / "changelog.d" / f"{name.removeprefix('n')}.md").write_text(text)
    return tmp_path


def run(root: Path, *args: str) -> int:
    return cl.main(["--root", str(root), *args])


def test_assemble_orders_sections_folds_unreleased_and_deletes_the_fragments(tmp_path, capsys):
    """The sections in CHANGELOG's order, whatever the fragments' names; `## Unreleased`'s
    entries first, a heading given twice merged; then the fragments, issue numbers in numeric
    order, each line as written; README.md kept."""
    root = tree(
        tmp_path,
        n1300="Tests and CI\n\n- A test entry, wrapped\n  and kept.\n",
        n99="Docs\n- A fragment's docs entry.\n",
        n1301="Docs\n\n- A later docs entry.\n\n",
        bridge=f"{BRIDGE}\n- A bridge entry, with a hard break:  \n  kept, as written.\n",
    )
    assert run(root, "assemble", "0.2.27") == 0
    assert (root / "CHANGELOG.md").read_text() == ASSEMBLED
    assert [p.name for p in (root / "changelog.d").iterdir()] == ["README.md"]
    assert capsys.readouterr().out == "CHANGELOG.md: ## 0.2.27; deleted: 4 fragments\n"


def test_without_unreleased_the_section_goes_above_the_last_release(tmp_path):
    """Once `## Unreleased` is gone, the fragments alone make the section, above the newest."""
    shipped = CHANGELOG.split("## 0.2.26", 1)[1]
    root = tree(tmp_path, "# Changelog\n\n## 0.2.26" + shipped, n7="Deploying\n- New.\n")
    assert run(root, "assemble", "0.2.27") == 0
    assert (root / "CHANGELOG.md").read_text() == (
        "# Changelog\n\n## 0.2.27\n\n**Changes since 0.2.26**\n\n**Deploying**\n\n- New.\n\n"
        "## 0.2.26" + shipped
    )


def test_show_prints_what_assemble_writes_and_changes_nothing(tmp_path, capsys):
    root = tree(tmp_path, n5="Docs\n- Five.\n")
    (root / "CHANGELOG.md").chmod(0o640)  # kept by assemble's replacement
    assert run(root, "show", "0.2.27") == 0
    shown = capsys.readouterr()
    assert shown.err == "would delete changelog.d/5.md\n"
    assert (root / "CHANGELOG.md").read_text() == CHANGELOG
    assert (root / "changelog.d/5.md").exists()
    assert run(root, "show", "0.2.26") == 1  # as assemble refuses it
    assert capsys.readouterr().err == "refused: CHANGELOG.md already has ## 0.2.26\n"
    assert run(root, "assemble", "0.2.27") == 0
    assert shown.out in (root / "CHANGELOG.md").read_text()
    assert sorted(p.name for p in root.iterdir()) == ["CHANGELOG.md", "changelog.d"]  # no temporary
    assert (root / "CHANGELOG.md").stat().st_mode & 0o777 == 0o640
    capsys.readouterr()
    assert run(tree(tmp_path / "b", n5="Docs\n- Five.\n"), "show") == 0
    assert capsys.readouterr().out.startswith("## Unreleased\n\n**Changes since 0.2.26**\n")


def test_check_passes_good_fragments_and_a_long_line_in_a_fenced_block(tmp_path, capsys):
    """A fence closes only on a line of its own character (a ``` line leaves a ~~~ block
    open), at least as long (CHANGELOG 0.2.9 quotes a ```text block inside a ````text one), with
    nothing after it (a ````sh line leaves a ```` block open). A fence may open on the bullet's
    own line, and ``` followed by a backtick on its line is inline code, no fence."""
    long = "x" * (cl.WIDTH + 1)
    nested = "Docs\n- Nested:\n  ````text\n  ```sh\n  ```\n  " + long + "\n  ````\n"
    root = tree(
        tmp_path,
        n1="Docs\n- One:\n\n  ```sh\n  " + long + "\n  ```\n",
        n2=nested,
        n3="Docs\n- ~~~sh\n  " + long + "\n  ~~~\n",
        n4="Docs\n- Tilde:\n  ~~~\n  ```\n  " + long + "\n  ~~~\n",
        n5="Docs\n- Info:\n  ````\n  ````sh\n  " + long + "\n  ````\n",
        n6="Docs\n- ``` ``!btw …`` ``` at the bullet's start is inline code.\n",
    )
    assert run(root, "check") == 0
    assert capsys.readouterr().out == "6 fragments: ok\n"
    (root / "changelog.d/2.md").write_text(nested + "  " + long + "\n")  # after the fence
    assert run(root, "check") == 1
    assert capsys.readouterr().err.startswith("refused: changelog.d/2.md:8: 103 characters")
    assert run(tmp_path / "none", "check") == 0  # no changelog.d: nothing to check


@pytest.mark.parametrize(
    ("name", "content", "refusal"),
    [
        ("1.md", "Doc\n- Typo.\n", "changelog.d/1.md:1: unknown section 'Doc': the first line"),
        ("1.md", "**Docs**\n- Bold.\n", "changelog.d/1.md:1: unknown section '**Docs**'"),
        ("1.md", "Docs\n\n\n", "changelog.d/1.md: no entry after its section line"),
        ("1.md", "Docs\n\nNo bullet.\n", "changelog.d/1.md:3: an entry starts with `- `"),
        ("1.md", "Docs\n-  \n  Text.\n", "changelog.d/1.md:2: an entry starts with `- ` and its"),
        ("1.md", "Docs\n- One\n one space.\n", "changelog.d/1.md:3: a line of an entry starts"),
        (
            "1.md",
            "Docs\n- Open:\n  ~~~text\n  x\n",
            "changelog.d/1.md: its fence ~~~ is never closed",
        ),
        ("1.md", "Docs\n- One.\n- \n", "changelog.d/1.md:3: an entry starts with `- ` and"),
        ("1.md", "Docs\n- ``` `x` ```\n  " + "z" * 99 + "\n", "changelog.d/1.md:3: 101 chara"),
        ("1.md", "Docs\n- One\nflush left.\n", "changelog.d/1.md:3: a line of an entry starts"),
        ("1.md", "Docs\n- " + "y" * 99 + "\n", "changelog.d/1.md:2: 101 characters; CHANGELOG"),
        ("1.md", "Docs\r\n- CRLF.\r\n", "changelog.d/1.md: a carriage return"),
        ("1.md", b"Docs\n- \xff\n", "changelog.d/1.md: not UTF-8"),
        ("notes.txt", "Docs\n- Not .md.\n", "changelog.d/notes.txt: not a fragment"),
        (".hidden.md", "Docs\n- Hidden.\n", "changelog.d/.hidden.md: not a fragment"),
    ],
)
def test_check_refuses_a_bad_fragment_and_assemble_writes_nothing(
    tmp_path, capsys, name, content, refusal
):
    root = tree(tmp_path, n2="Docs\n- Good.\n")
    path = root / "changelog.d" / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    for args in (["check"], ["show"], ["assemble", "0.2.27"]):
        assert run(root, *args) == 1
        assert capsys.readouterr().err.startswith(f"refused: {refusal}")
    assert (root / "CHANGELOG.md").read_text() == CHANGELOG
    assert path.exists() and (root / "changelog.d/2.md").exists()


def test_a_directory_or_a_link_in_changelog_d_is_refused(tmp_path, capsys):
    """A link could make CI read, or `assemble` delete, a file outside the checkout."""
    root = tree(tmp_path)
    (root / "changelog.d/sub.md").mkdir()
    (tmp_path / "outside").write_text("Docs\n- Outside.\n")
    (root / "changelog.d/link.md").symlink_to(tmp_path / "outside")
    assert run(root, "check") == 1
    assert "changelog.d/link.md, changelog.d/sub.md: not a fragment" in capsys.readouterr().err
    other = tree(tmp_path / "other")
    shutil.rmtree(other / "changelog.d")
    (other / "changelog.d").symlink_to(root / "changelog.d")
    assert run(other, "check") == 1
    assert "changelog.d is a symbolic link" in capsys.readouterr().err
    (other / "changelog.d").unlink()
    (other / "changelog.d").mkdir()
    (other / "CHANGELOG.md").unlink()
    (other / "CHANGELOG.md").symlink_to(root / "CHANGELOG.md")
    assert run(other, "assemble", "0.2.27") == 1
    assert capsys.readouterr().err == "refused: CHANGELOG.md is not a regular file\n"
    assert (other / "CHANGELOG.md").is_symlink() and (
        root / "CHANGELOG.md"
    ).read_text() == CHANGELOG


ARABIC = "\u0660.2.27"  # an Arabic-Indic zero, which `\\d` would take
BOLD = "# Changelog\n\n## Unreleased\n\n**Docs**\n\n- Docs.\n\n{}\n\n- Moved.\n"


@pytest.mark.parametrize(
    ("version", "changelog", "refusal"),
    [
        ("0.2.27rc1", CHANGELOG, "'0.2.27rc1' is no release version X.Y.Z"),
        ("Unreleased", CHANGELOG, "'Unreleased' is no release version X.Y.Z"),
        ("0.2.26", CHANGELOG, "CHANGELOG.md already has ## 0.2.26"),
        ("0.2.27", "# Changelog\n\n## 0.2.26\n", "nothing to assemble"),
        ("0.2.27", "# Changelog\n\n## Unreleased\n\n- Loose.\n", "CHANGELOG.md:5: text under"),
        ("0.2.27", "# Changelog\n\n## Unreleased\n\n**Upgrade notes.**\n", "CHANGELOG.md:5: ##"),
        (ARABIC, CHANGELOG, f"{ARABIC!r} is no release version X.Y.Z"),
        ("0.2.27", BOLD.format("**The files host**, later"), "CHANGELOG.md:9: ## Unreleased has"),
        ("0.2.27", BOLD.format("**Tests and CI** "), "CHANGELOG.md:9: ## Unreleased has '**Tests"),
    ],
)
def test_assemble_refusals(tmp_path, capsys, version, changelog, refusal):
    """A bold line under `## Unreleased` that isn't exactly a section's heading would fold its
    entries into the section above; a version takes ASCII digits alone."""
    root = tree(tmp_path, changelog)
    assert run(root, "assemble", version) == 1
    assert capsys.readouterr().err.startswith(f"refused: {refusal}")
    assert (root / "CHANGELOG.md").read_text() == changelog


def test_a_fragment_left_beside_a_new_release_section_is_refused(tmp_path, capsys):
    """CI's `check --base HEAD^1`: a fragment merged after the version PR ran `assemble` stays
    beside the new `## X.Y.Z`, which would ship without it. A tree that adds no release section
    keeps its fragments, and a base git can't read refuses."""
    root = tree(tmp_path, n5="Docs\n- Five.\n")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (["init", "-q"], ["add", "CHANGELOG.md"], ["commit", "--no-gpg-sign", "-qm", "b"]):
        subprocess.run([*git, *args], check=True, env=env)  # noqa: S603 - git, an argv
    assert run(root, "check", "--base", "HEAD") == 0
    (root / "CHANGELOG.md").rename(root / "kept.md")
    (root / "CHANGELOG.md").symlink_to(root / "kept.md")
    assert run(root, "check", "--base", "HEAD") == 1
    assert capsys.readouterr().err == "refused: CHANGELOG.md is not a regular file\n"
    (root / "CHANGELOG.md").unlink()
    (root / "kept.md").rename(root / "CHANGELOG.md")
    assert run(root, "check", "--base", "nonesuch") == 1
    assert "can't read CHANGELOG.md at nonesuch" in capsys.readouterr().err
    (root / "CHANGELOG.md").write_text(CHANGELOG.replace("## 0.2.26", "## 0.2.27\n\n## 0.2.26"))
    assert run(root, "check", "--base", "HEAD") == 1
    assert capsys.readouterr().err.startswith(
        "refused: changelog.d/5.md: left when ## 0.2.27 was assembled"
    )
    (root / "changelog.d/5.md").unlink()
    assert run(root, "check", "--base", "HEAD") == 0


def test_a_fragment_assemble_cannot_delete_is_named(tmp_path, capsys, monkeypatch):
    root = tree(tmp_path, n5="Docs\n- Five.\n", n6="Docs\n- Six.\n")

    def unlink(path: Path) -> None:
        raise PermissionError(f"denied: {path.name}")

    monkeypatch.setattr(Path, "unlink", unlink)
    assert run(root, "assemble", "0.2.27") == 1
    assert capsys.readouterr().err == (
        "refused: ## 0.2.27 written, but denied: 5.md: delete by hand: "
        "changelog.d/5.md changelog.d/6.md\n"
    )
    assert "- Six." in (root / "CHANGELOG.md").read_text()


def test_the_files_are_utf_8_whatever_the_locale(tmp_path):
    """Under `LC_ALL=C` without UTF-8 mode, Python's default encoding is ASCII: git's output,
    CHANGELOG.md, what `show` prints and what `assemble` writes are still UTF-8."""
    root = tree(tmp_path, CHANGELOG.replace("Shipped.", "Shipped — §1."), n5="Docs\n- Five §.\n")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env |= {"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    tool = [sys.executable, str(Path(cl.__file__)), "--root", str(root)]
    for argv in (
        [*git, "init", "-q"],
        [*git, "add", "CHANGELOG.md"],
        [*git, "commit", "--no-gpg-sign", "-qm", "b"],
        [*tool, "check", "--base", "HEAD"],
        [*tool, "show", "0.2.27"],
        [*tool, "assemble", "0.2.27"],
    ):
        done = subprocess.run(argv, check=True, env=env, capture_output=True)  # noqa: S603
        if "show" in argv:
            shown = done.stdout.decode()
    assert "- Five §." in shown and shown in (root / "CHANGELOG.md").read_text(encoding="utf-8")


def test_an_unreadable_file_is_refused_without_a_traceback(tmp_path, capsys):
    root = tree(tmp_path, n5="Docs\n- Five.\n")
    (root / "CHANGELOG.md").write_bytes(b"# Changelog\n\n\xff\n")
    assert run(root, "show", "0.2.27") == 1
    assert capsys.readouterr().err.startswith("refused: CHANGELOG.md: not UTF-8 (invalid start")
    if os.geteuid() != 0:  # root reads it anyway
        (root / "changelog.d/5.md").chmod(0)
        assert run(root, "check") == 1
        assert capsys.readouterr().err.startswith("refused: [Errno 13] Permission denied: ")
