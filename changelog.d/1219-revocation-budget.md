The files host

- **Rechecking a share or live link whose ref is listed no longer spends the budget its
  owner's revocation needs, while the hour's listings last** (#1219; `workshop/files/README.md`,
  *Share links* and *Live links*; SPEC §10.7). The listings, 3,600 an hour for every
  repository, have no cap for each one: someone holding one live link with ten versions can
  spend them in about 55 minutes, and revocations then wait for the hourly check (a cap is a
  follow-up). A renamed repository is an exception too: its refs can't be listed under the old
  name, so its holders' rechecks and its owner's revocation share the rechecks' budget below.
  - A share's recheck (`POST /_zab/recheck/<repo>/<sha>`, which `zab share --revoke` asks) now
    lists the repository's refs first, as the live recheck does, and answers `kept` while the
    share's ref is there, with no API call. Anyone holding a share link, or a live link, whose
    redirect names its current share, could ask that recheck every 10 seconds and spend the
    repository's 30 share rechecks an hour in about 5 minutes; the owner's revocation then
    waited for the hourly check.
  - A revocation, a recheck that finds a ref gone, which only the owner can make so, has a
    budget of its own: 30 an hour for each repository, 120 an hour for all of them. It checks
    every share of the repository the recheck's share or link came from, so one revocation
    takes every version of a live link. The share rechecks' budget, also 30 an hour for each
    repository and 120 for all, is left to rechecks whose refs can't be listed (a renamed
    repository, or the hour's 3,600 listings spent). Four repositories' rechecks could spend
    those 120 for every other repository before.
  - With the hour's listings spent, the live recheck answers 503, and a share's recheck still
    checks, on the share rechecks' budget, every share of its repository, so `zab share
    --revoke` can stop a live link's current target through it.
  - The release needs `!upgrade-files` after `!upgrade-server`: `workshop/files/server.py`
    changed, so its `files_tree` differs.
