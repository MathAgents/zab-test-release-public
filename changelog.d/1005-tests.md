Tests and CI

- Automatic disk growth's tests kill the review of #1003's four surviving mutants: the month-end
  run waits for a growth, two growths of one workshop run side by side, a restart takes each
  record's own count of failures when a `cleared` record was lost, and a read made before the
  last try, still fresh, grows nothing (#1005).
