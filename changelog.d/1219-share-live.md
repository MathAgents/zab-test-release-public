The bridge, on the participants' VMs and your own machines

- **`zab share --live` recovers from three rare failures, and never overwrites a concurrent
  run's update** (#1219; SPEC §10.7; `workshop/files/README.md`, *Live links*):
  - **A failed opening no longer leaves the live link on a withdrawn share.** The files host
    moves the link while the new share is opened, so a run that never got the opening's 200 may
    have moved it all the same. The run withdrew the share and left the live ref on it, so the
    hourly check revoked the share and the link answered Not found until the next successful
    run. Now the run first puts the live ref back on GitHub to the version before, or deletes a
    first run's, only while it still names this run's share, and asks the server to follow it.
    A files host with #1219's server half follows at once; an older one at its next hourly
    check that reaches GitHub, the link leading to the withdrawn version until then. When the
    ref can't be put back, or another run has moved it on since and may put it back to this
    version, or the move's answer was lost and it may land yet, the share is kept and the run
    says so, with its link (after a lost answer, not to be removed before a later run has moved
    the link on); a move that GitHub refused for its lease landed nothing, and its share goes.
  - **A run moves the live ref only from the value it read**, all its tokens or none: a run
    started before another one's update no longer overwrites it.
  - **`zab share --revoke` of a live link stops its current version even while the live recheck
    answers 503** (the hour's listings taken by others). It retried that recheck for all but 3
    of its 45 seconds, leaving the share rechecks one try at most, the oldest version's first.
    It now asks the live recheck alone for 11 seconds, each request within them, the last past
    the token's 10 that the run's own recheck may hold; then each version's recheck, the link's
    current version first, and the live one after them.
  - **A first run's link that the server doesn't hold yet is no longer called revoked by the
    organizers**, with advice to revoke the name. Its token is new, so no one can have revoked
    it: the run follows it as a move not taken yet.
