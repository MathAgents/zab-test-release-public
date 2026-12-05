Tests and CI

- The files host bootstrap's offline test pins step 7's own `enable --now` of the timer, right
  after its run and before the status is read, and the block's stop where that enable fails;
  and that after each of step 7's stops the clean-up still removes step 6's temporary
  Caddyfile and a `Caddyfile.new`, and starts the timer again (#1138). Each fails with the
  line it pins taken out, which no test caught before.
