# Changelog fragments

Each pull request adds its `CHANGELOG.md` entry here, as a file of its own, `changelog.d/<issue or slug>.md`, rather than under `CHANGELOG.md`'s headings, so that sibling pull requests don't conflict there (#1274). A release's version PR assembles the fragments into its section of `CHANGELOG.md` and deletes them.

A fragment's first line names its section, exactly one of: `The admin server`, `The files host`, `The bridge, on the participants' VMs and your own machines`, `Workshop scripts and the admin bot`, `Deploying`, `Images`, `Docs`, `Tests and CI`, `Known limits`. The rest is the entry, as `CHANGELOG.md` writes one: a bullet, `- `, its lines indented two spaces and wrapped at 100 characters. A change for two sections takes two fragments, such as `1274.md` and `1274-docs.md`. This pull request's own:

```markdown
Tests and CI

- Each pull request adds its CHANGELOG entry as a fragment, `changelog.d/<issue or slug>.md`, …
```

`python3 tools/changelog.py check` checks every fragment, as CI does, and `python3 tools/changelog.py show` prints the section they make.
