The files host

- **A live link's move cut short is finished at the next recheck** (#1219;
  `workshop/files/README.md`, *A move cut short*). A move that the server cut between taking
  the new share and pointing the link at it (a lock's timeout, a restart), a first run's
  included, waited for the hourly check, since the retried opening serves the share without a
  move. The live recheck, which `zab share --live` asks, now finishes it, under the
  repository's gate after a fresh fetch, so never back past a newer version, and only to a
  share the server holds already, at the cost of a fetch and one API call. The same recheck
  follows a live ref put back to a version the server holds, which `zab share --live` does
  after a failed opening from #1219's bridge half (#1284). A git error in a recheck, the
  finish's or any other, answers 503, never the 404 that the bridge takes for a revocation,
  and a ref lock that a restart left is swept first. The release needs `!upgrade-files` after
  `!upgrade-server`: `workshop/files/server.py` changed.
