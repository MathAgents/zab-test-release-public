The bridge, on the participants' VMs and your own machines

- With steering on, the default, a message sent while a Claude turn waits for a background
  command no longer waits for the command to end (#1065). Claude Code 2.1.311 holds a turn open
  until a command it ran in the background ends or reaches its time limit; the bridge now keeps
  the turn's input open for as long as the command runs, so the message is taken in and
  answered by a loop of its own. The turn still shows Working until the command ends, then
  posts all its answers. The agents' instructions say what a background command costs the
  turn, and to run anything longer than a few minutes as a `zab job`.
