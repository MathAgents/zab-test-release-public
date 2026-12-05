#!/usr/bin/env python3
"""The CHANGELOG's fragments (#1274; changelog.d/README.md).

    python3 tools/changelog.py check [--base REV]
    python3 tools/changelog.py show [X.Y.Z]
    python3 tools/changelog.py assemble X.Y.Z

Each pull request adds its entry as a fragment, `changelog.d/<issue or slug>.md`, rather than
under `CHANGELOG.md`'s headings, so that sibling pull requests don't conflict there. A fragment's
first line names its section, one of `SECTIONS`; the rest is the entry, as CHANGELOG writes it.

- `check` refuses a fragment with an unknown section, no entry, or lines that aren't wrapped as
  CHANGELOG's are: a bullet, `- `, then indented lines, each at most `WIDTH` characters outside a
  fenced block. With `--base`, the commit before (CI's `changelog` job: the merge's first
  parent), it also refuses any fragment left when this tree adds a release's `## X.Y.Z`: one
  merged after the version PR ran `assemble` would miss that release's notes.
- `show` prints the release section that `assemble` would write, and names the fragments it would
  delete.
- `assemble X.Y.Z`, in the version PR, writes `## X.Y.Z` into CHANGELOG.md: `**Changes since
  <previous>**`, then each section in `SECTIONS` order, the entries still under `## Unreleased`
  first, which it replaces, then the fragments, by name. It deletes the fragments. The summary
  and the upgrade notes are written above `**Changes since …**` by hand.

The standard library, and git for `--base`. Exit status 1 on any refusal, with nothing written,
but for a fragment `assemble` couldn't delete once it wrote CHANGELOG.md, which it names.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: CHANGELOG's sub-headings, in a release section's order.
SECTIONS = (
    "The admin server",
    "The files host",
    "The bridge, on the participants' VMs and your own machines",
    "Workshop scripts and the admin bot",
    "Deploying",
    "Images",
    "Docs",
    "Tests and CI",
    "Known limits",
)
WIDTH = 100  # pyproject.toml's line-length, which CHANGELOG wraps at
FRAGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")
HEADING = re.compile(r"\*\*(.+)\*\*")
RELEASE = re.compile(r"## ([0-9]+\.[0-9]+\.[0-9]+)(?![0-9])")
FENCE = re.compile(r"\s*(`{3,}|~{3,})")


class Refused(Exception):
    pass


def fragments(root: Path) -> list[Path]:
    """The fragments, by name, issue numbers in numeric order; anything else in the directory
    but README.md is refused."""
    folder = root / "changelog.d"
    if folder.is_symlink():  # never read or delete through a link (Codex round 3)
        raise Refused("changelog.d is a symbolic link, not a directory of fragments")
    if not folder.is_dir():
        return []
    found, wrong = [], []
    for path in folder.iterdir():
        if path.name == "README.md":
            continue
        good = not path.is_symlink() and path.is_file() and FRAGMENT.fullmatch(path.name)
        (found if good else wrong).append(path)
    if wrong:
        names = ", ".join(sorted(f"changelog.d/{p.name}" for p in wrong))
        raise Refused(f"{names}: not a fragment, which is a file changelog.d/<issue or slug>.md")
    number = re.compile(r"[0-9]+")

    def key(path: Path) -> tuple[int, int, str]:
        m = number.match(path.name)
        return (0, int(m.group()), path.name) if m else (1, 0, path.name)

    return sorted(found, key=key)


def parse(path: Path) -> tuple[str, list[str]]:
    """A fragment's section and its entry's lines, or `Refused` naming the line."""
    name = f"changelog.d/{path.name}"
    raw = path.read_bytes()
    try:
        text = raw.decode()
    except UnicodeDecodeError as e:
        raise Refused(f"{name}: not UTF-8 ({e.reason} at byte {e.start})") from None
    if "\r" in text:
        raise Refused(f"{name}: a carriage return; CHANGELOG's line ends are LF alone")
    lines = text.split("\n")
    section = lines[0].strip()
    if section not in SECTIONS:
        known = "; ".join(SECTIONS)
        raise Refused(f"{name}:1: unknown section {section!r}: the first line is one of: {known}")
    kept = [i for i in range(1, len(lines)) if lines[i].strip()]
    if not kept:
        raise Refused(f"{name}: no entry after its section line")
    body = lines[kept[0] : kept[-1] + 1]
    if not body[0].startswith("- "):
        raise Refused(f"{name}:{kept[0] + 1}: an entry starts with `- ` and its text")
    fence = ""  # the open fence: closed by its own character, at least as long, alone
    for n, line in enumerate(body, start=kept[0] + 1):
        if line and not line.startswith(("- ", "  ")):
            raise Refused(f"{name}:{n}: a line of an entry starts with `- ` or two spaces")
        content = line.lstrip(" ")  # without the indent, and an opener without its bullet
        if not fence and content.startswith("- "):
            if not content[2:].strip():
                raise Refused(f"{name}:{n}: an entry starts with `- ` and its text")
            content = content[2:]
        m = FENCE.match(content)
        if m and m.group(1)[0] == "`" and "`" in content[m.end() :]:
            m = None  # inline code, as ``` `x` ```: a backtick fence's info has no backtick
        if m and not fence:
            fence = m.group(1)
        elif fence:
            mark = m.group(1) if m else ""
            if mark[:1] == fence[0] and len(mark) >= len(fence) and content.strip() == mark:
                fence = ""
        elif len(line) > WIDTH:
            raise Refused(f"{name}:{n}: {len(line)} characters; CHANGELOG wraps at {WIDTH}")
    if fence:  # left open, it would make the rest of CHANGELOG.md a code block
        raise Refused(f"{name}: its fence {fence} is never closed")
    return section, body


def unreleased(lines: list[str]) -> tuple[int, int, dict[str, list[str]]]:
    """Where `## Unreleased` starts and ends in CHANGELOG.md, and its entries by section, a
    heading given twice merged; with no such section, both are where `## X.Y.Z` goes."""
    starts = [i for i, line in enumerate(lines) if line == "## Unreleased"]
    if not starts:
        at = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
        return at, at, {}
    start = starts[0]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    blocks: list[tuple[str, list[str]]] = []
    for i in range(start + 1, end):
        if lines[i].startswith("**"):  # a heading exactly, or its entries would fold above
            m = HEADING.fullmatch(lines[i])
            if not m or m.group(1) not in SECTIONS:
                raise Refused(f"CHANGELOG.md:{i + 1}: ## Unreleased has {lines[i]!r}, which is "
                              "no section's heading: move its entries by hand first")  # fmt: skip
            blocks.append((m.group(1), []))
        elif blocks:
            blocks[-1][1].append(lines[i])
        elif lines[i].strip():
            raise Refused(f"CHANGELOG.md:{i + 1}: text under ## Unreleased before a section")
    entries: dict[str, list[str]] = {}
    for name, block in blocks:
        kept = [i for i, line in enumerate(block) if line.strip()]
        entries.setdefault(name, []).extend(block[kept[0] : kept[-1] + 1] if kept else [])
    return start, end, entries


def changelog(root: Path) -> str:
    """CHANGELOG.md's text, from a regular file: never through a link (Codex round 4)."""
    path = root / "CHANGELOG.md"
    if path.is_symlink() or not path.is_file():
        raise Refused("CHANGELOG.md is not a regular file")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise Refused(f"CHANGELOG.md: not UTF-8 ({e.reason} at byte {e.start})") from None


def releases(text: str) -> set[str]:
    return {m.group(1) for line in text.split("\n") if (m := RELEASE.match(line))}


def check(root: Path, base: str | None) -> list[Path]:
    """Every fragment parsed; with `base`, none left if this tree adds a release section."""
    paths = fragments(root)
    for path in paths:
        parse(path)
    if base is not None and paths:
        argv = ["git", "-C", str(root), "show", f"{base}:CHANGELOG.md"]
        shown = subprocess.run(argv, capture_output=True, encoding="utf-8")  # noqa: S603 - an argv
        if shown.returncode:
            raise Refused(f"can't read CHANGELOG.md at {base}: {shown.stderr.strip()}")
        added = sorted(releases(changelog(root)) - releases(shown.stdout))
        if added:
            names = ", ".join(f"changelog.d/{p.name}" for p in paths)
            raise Refused(f"{names}: left when ## {added[0]} was assembled, as a pull request "
                          f"merged after `assemble` leaves it: move it into ## {added[0]} by "
                          "hand and delete it")  # fmt: skip
    return paths


def section(root: Path, version: str) -> tuple[list[str], list[Path], int, int, list[str]]:
    """The release section's lines, the fragments, where it goes, and CHANGELOG's lines."""
    paths = fragments(root)
    parsed = [parse(p) for p in paths]
    lines = changelog(root).split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    start, end, entries = unreleased(lines)
    for name, body in parsed:
        entries.setdefault(name, []).extend(body)
    if not any(entries.values()):
        raise Refused("nothing to assemble: no fragment, and no entry under ## Unreleased")
    out = [f"## {version}", ""]
    previous = next((m.group(1) for line in lines[end:] if (m := RELEASE.match(line))), None)
    if previous:
        out += [f"**Changes since {previous}**", ""]
    for name in SECTIONS:
        if entries.get(name):
            out += [f"**{name}**", "", *entries[name], ""]
    return out, paths, start, end, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout (default: this)")
    sub = parser.add_subparsers(dest="command", required=True)
    checking = sub.add_parser("check", help="validate every fragment")
    checking.add_argument("--base", help="the commit before: refuse fragments left by a release")
    show = sub.add_parser("show", help="print what assemble would write")
    show.add_argument("version", nargs="?", default="Unreleased")
    assemble = sub.add_parser("assemble", help="write ## X.Y.Z and delete the fragments")
    assemble.add_argument("version")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            paths = check(args.root, args.base)
            print(f"{len(paths)} fragment{'s'[: len(paths) != 1]}: ok")
            return 0
        version = args.version
        shown = args.command == "show" and version == "Unreleased"
        if not shown and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise Refused(f"{version!r} is no release version X.Y.Z")
        out, paths, start, end, lines = section(args.root, version)
        if version in releases("\n".join(lines)):
            raise Refused(f"CHANGELOG.md already has ## {version}")
        if args.command == "show":
            sys.stdout.flush()  # UTF-8 whatever the locale, as CHANGELOG.md is (Codex round 6)
            sys.stdout.buffer.write(("\n".join(out) + "\n").encode())
            sys.stdout.buffer.flush()
            for path in paths:
                print(f"would delete changelog.d/{path.name}", file=sys.stderr)
            return 0
        target = args.root / "CHANGELOG.md"
        text = "\n".join([*lines[:start], *out, *lines[end:]]) + "\n"
        handle, temporary = tempfile.mkstemp(dir=args.root, prefix=".CHANGELOG.md.")
        try:  # replaced whole, or not at all; the temporary file is this run's own
            with os.fdopen(handle, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(temporary, target.stat().st_mode & 0o7777)
            os.replace(temporary, target)
        except OSError:
            Path(temporary).unlink(missing_ok=True)
            raise
        for n, path in enumerate(paths):
            try:
                path.unlink()
            except OSError as e:
                left = " ".join(f"changelog.d/{p.name}" for p in paths[n:])
                raise Refused(f"## {version} written, but {e}: delete by hand: {left}") from None
        print(f"CHANGELOG.md: ## {version}; deleted: {len(paths)} fragment{'s'[: len(paths) != 1]}")
        return 0
    except (Refused, OSError) as e:  # an unreadable file too, named, with no traceback
        print(f"refused: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
