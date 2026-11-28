"""The files host's one-time bootstrap (workshop/files/README.md, *The in-band update's bootstrap
(once)*; #993, slice 5), offline: the README's block itself, run with bash under a root that
stands for `/` (`ZAB_BOOTSTRAP_ROOT`, its one seam), with fakes for sudo, journalctl, systemctl,
getent, useradd, systemd-tmpfiles and caddy, and the real ssh-keygen, install, sed and cmp. Above
all, that it never takes the key that logged the session in out of authorized_keys."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
README = (ROOT / "workshop/files/README.md").read_text()
SECURITY = (ROOT / "SECURITY.md").read_text()
HELPER = ROOT / "workshop/adminserver/files-host"
(BLOCK,) = [b for b in re.findall(r"^```bash\n(.*?)^```$", README, re.S | re.M)
            if "ZAB_BOOTSTRAP_ROOT" in b]  # fmt: skip

KEYGEN = shutil.which("ssh-keygen") or "ssh-keygen"
pytestmark = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="no ssh-keygen")
#: Another ed25519 key than SECURITY.md's: GitHub's host key (github-known-hosts).
OTHER_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"

FAKES = {
    # sudo: the command itself, without -u USER (one user here)
    "sudo": '#!/bin/bash\n[ "$1" != -u ] || shift 2\nexec "$@"\n',
    # sshd's lines: $FAKE_JOURNAL's, or this session's alone, with the key the test says
    "journalctl": """#!/bin/sh
if [ -n "$FAKE_JOURNAL" ]; then printf '%s\\n' "$FAKE_JOURNAL"; exit 0; fi
line="Accepted publickey for $USER from 10.0.0.9 port 4242 ssh2: ED25519 $FAKE_LOGIN"
[ "$FAKE_LOGIN" = none ] || echo "$line"
""",
    "getent": '#!/bin/sh\n[ -e "$ZAB_BOOTSTRAP_ROOT/useradd" ]\n',
    "useradd": '#!/bin/sh\necho "$@" >> "$ZAB_BOOTSTRAP_ROOT/useradd"\n',
    "systemd-tmpfiles": '#!/bin/sh\necho "tmpfiles $*" >> "$ZAB_BOOTSTRAP_ROOT/calls"\n',
    "caddy": """#!/bin/sh
echo "caddy $*" >> "$ZAB_BOOTSTRAP_ROOT/calls"
said="Error: adapting config: unrecognized directive: x"
case " $FAIL " in *" validate "*) echo "$said" >&2; exit 1 ;; esac
""",
    # step 8's rename, which moves nothing when the test says so
    "mv": '#!/bin/sh\ncase " $FAIL $* " in *" mv "*authorized_keys.new*) exit 0 ;; esac\n'
    'case " $FAIL $* " in *" mv-caddy "*Caddyfile.new*) exit 1 ;; esac\n'
    'exec /usr/bin/mv "$@"\n',
    # files.css and the status, as Caddy would serve them once it runs
    "curl": """#!/bin/sh
echo "curl $*" >> "$ZAB_BOOTSTRAP_ROOT/calls"
for a; do url=$a; done
case $url in
  */_zab/files-host/request.json)
    case " $FAIL " in *" request "*) printf 000; exit 7 ;; *) printf 404 ;; esac ;;
  */_zab/static/files.css) case " $FAIL " in *" css "*) exit 22 ;; esac ;;
  */_zab/update/status.json) cat "$ZAB_BOOTSTRAP_ROOT/var/lib/zab-files-update/status/"* ;;
esac
""",
    # the helper's run, with no request: ready when it has no status yet (update.ready), or
    # the status left as it is, the last plan's end (#1132)
    "systemctl": """#!/bin/sh
echo "systemctl $*" >> "$ZAB_BOOTSTRAP_ROOT/calls"
case " $FAIL " in *" restart-caddy "*) [ "$*" != "restart caddy" ] || exit 1 ;; esac
case " $FAIL " in *" helper "*) [ "$*" != "start zab-files-update.service" ] || exit 1 ;; esac
if [ "$*" = "start zab-files-update.service" ]; then
  mkdir -p "$ZAB_BOOTSTRAP_ROOT/var/lib/zab-files-update/status"
  status="$ZAB_BOOTSTRAP_ROOT/var/lib/zab-files-update/status/status.json"
  [ -e "$status" ] || echo '{"version": 1, "plan": "", "phase": "ready"}' > "$status"
fi
""",
    # install: as the real one, without the owner and group a test can't give
    "install": """#!/bin/bash
args=()
while [ $# -gt 0 ]; do case $1 in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac; done
exec /usr/bin/install "${args[@]}"
""",
}


def fingerprint(public: str) -> str:
    done = subprocess.run([KEYGEN, "-lf", "-"], input=public, capture_output=True,  # noqa: S603
                          text=True, check=True)  # fmt: skip
    return done.stdout.split()[1]


def keypair(tmp: Path, name: str) -> str:
    subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f",  # noqa: S603
                    tmp / name], check=True)  # fmt: skip
    return (tmp / f"{name}.pub").read_text().strip()


class Host:
    """A files host's `/` under `root`, running a release with the helper, its authorized_keys
    holding another key, the dedicated one and a comment."""

    def __init__(self, tmp: Path) -> None:
        self.root, self.bin = tmp / "root", tmp / "bin"
        self.bin.mkdir()
        for name, text in FAKES.items():
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        helper = self.root / "opt/zab-files/workshop/adminserver/files-host"
        shutil.copytree(HELPER, helper, ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "opt/zab-files/workshop/files").mkdir(parents=True)
        shutil.copy(ROOT / "workshop/files/Caddyfile", self.root / "opt/zab-files/workshop/files")
        for d in ("etc/zab-files", "etc/systemd/system", "etc/tmpfiles.d", "etc/caddy", "tmp",
                  "home/ubuntu/.ssh"):  # fmt: skip
            (self.root / d).mkdir(parents=True, exist_ok=True)
        shutil.copy(helper / "zab-files.service", self.root / "etc/systemd/system")
        self.caddyfile = self.root / "etc/caddy/Caddyfile"
        self.caddyfile.write_text("files.example.org {\n\treverse_proxy 127.0.0.1:8080\n}\n")
        self.dedicated = keypair(tmp, "zab-deployer")
        self.other = keypair(tmp, "an-old-laptop")
        self.keys = self.root / "home/ubuntu/.ssh/authorized_keys"
        self.keys.write_text(f"{self.other}\n# a comment\n{self.dedicated}\n")
        self.fp = fingerprint(self.dedicated)

    def run(
        self,
        login: str | None = None,
        fail: str = "",
        journal: str = "",
        **values: str,
    ) -> subprocess.CompletedProcess:
        given = {"FILES_HOST": "files.example.org", "SCRATCH": "zab-scratch",
                 "REQUEST_URL": "https://admin.example.org/_zab/files-host/request.json",
                 "DEDICATED_FP": self.fp,
                 "PUBLIC_REPO": "https://github.com/Example/zab.git", **values}  # fmt: skip
        script = BLOCK
        for name, value in given.items():
            script, n = re.subn(rf"^{name}=.*$", f"{name}={value}", script, count=1, flags=re.M)
            assert n == 1, name
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": "/home/ubuntu", "USER": "ubuntu",
               "ZAB_BOOTSTRAP_ROOT": str(self.root), "FAKE_LOGIN": login or self.fp,
               "SSH_CONNECTION": "10.0.0.9 4242 10.0.0.1 22", "LANG": "C.UTF-8",
               "FAIL": fail, "FAKE_JOURNAL": journal, "TMPDIR": str(self.root / "tmp")}  # fmt: skip
        return subprocess.run(["/bin/bash", "-c", script], env=env, capture_output=True,  # noqa: S603
                              text=True, check=False, timeout=60)  # fmt: skip


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_the_bootstrap_installs_the_helper_and_keeps_the_dedicated_key_alone(host):
    done = host.run()
    assert done.returncode == 0, done.stdout + done.stderr
    oks = [line for line in done.stdout.splitlines() if line.startswith("ok: ")]
    assert len(oks) == 9, done.stdout
    pub = (host.root / "etc/zab-files/selftest/id_ed25519.pub").read_text()
    assert done.stdout.rstrip("\n").endswith(pub.rstrip("\n"))  # the one key printed, public
    assert "PRIVATE KEY" not in done.stdout
    assert host.keys.read_text() == host.dedicated + "\n"
    assert host.other in (host.keys.parent / "authorized_keys.before-bootstrap").read_text()
    toml = (host.root / "etc/zab-files/update.toml").read_text()
    assert toml == ('host = "files.example.org"\nrelease = "final"\n'
                    'repo = "https://github.com/Example/zab.git"\n'
                    'request = "https://admin.example.org/_zab/files-host/request.json"\n'
                    'scratch = "zab-scratch"\n')  # fmt: skip
    signers = (host.root / "etc/zab-files/allowed_signers").read_text()
    assert signers.strip() in SECURITY
    for unit in ("zab-files-update.service", "zab-files-update.timer"):
        assert (host.root / "etc/systemd/system" / unit).read_bytes() == (
            HELPER / unit
        ).read_bytes()
    calls = (host.root / "calls").read_text().splitlines()
    assert "systemctl enable --now zab-files-update.timer" in calls
    assert "systemctl restart zab-files" not in calls  # the unit was the privileged copy already
    assert "files.example.org {" in (host.root / "etc/caddy/Caddyfile").read_text()
    assert "systemctl restart caddy" in calls and "systemctl reload caddy" not in calls  # admin off
    assert any(c.startswith("curl ") and c.endswith("/_zab/update/status.json") for c in calls)
    assert "--user-group" in (host.root / "useradd").read_text()
    # zab-files-selftest reaches its key by name; /etc/zab-files still lists to no one
    assert (host.root / "etc/zab-files").stat().st_mode & 0o777 == 0o711


def test_the_bootstrap_runs_again_and_changes_nothing(host):
    assert host.run().returncode == 0
    key = (host.root / "etc/zab-files/selftest/id_ed25519").read_bytes()
    again = host.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert (host.root / "etc/zab-files/selftest/id_ed25519").read_bytes() == key
    assert host.keys.read_text() == host.dedicated + "\n"
    assert (host.root / "useradd").read_text().count("zab-files-selftest") == 1
    assert (
        "systemctl restart caddy"
        not in (host.root / "calls")
        .read_text()
        .split("systemctl start zab-files-update.service")[-1]
    )  # the second run restarted no Caddy
    assert "ok: Caddy runs the release's Caddyfile already" in again.stdout


def test_a_session_of_another_key_changes_nothing(host):
    """The lockout guard: a session logged in with another key than the dedicated one stops
    before anything changes, authorized_keys first."""
    before = host.keys.read_text()
    done = host.run(login=fingerprint(host.other))
    assert done.returncode != 0 and "stopped: this session logged in with" in done.stdout
    assert host.keys.read_text() == before
    assert not (host.root / "etc/zab-files/update.toml").exists()
    assert not (host.root / "useradd").exists()


def test_a_dedicated_key_authorized_keys_lacks_stops_before_anything(host):
    host.keys.write_text(f"{host.other}\n")
    done = host.run()
    assert "holds the dedicated key 0 times, not once" in done.stdout
    assert host.keys.read_text() == f"{host.other}\n"


@pytest.mark.parametrize(
    ("values", "said"),
    [
        ({"ALLOWED": f"'x@example.org namespaces=\"git\" {OTHER_KEY}'"},
         "ALLOWED is not SECURITY.md's line"),
        ({"REQUEST_URL": "http://10.0.0.1/request.json"}, "https (http on an rc test host alone)"),
        ({"DEDICATED_FP": "SHA256:short"}, "DEDICATED_FP="),
    ],
)  # fmt: skip
def test_values_that_dont_hold_stop_before_anything(host, values, said):
    before = host.keys.read_text()
    done = host.run(**values)
    assert done.returncode != 0 and said in done.stdout, done.stdout + done.stderr
    assert host.keys.read_text() == before


def test_an_rc_test_host_takes_a_plain_http_request(host):
    done = host.run(RELEASE_KIND="rc", REQUEST_URL="http://10.0.0.1/_zab/files-host/request.json")
    assert done.returncode == 0, done.stdout + done.stderr
    toml = (host.root / "etc/zab-files/update.toml").read_text()
    assert 'release = "rc"\n' in toml and toml.endswith("allow_http_request = true\n")


def test_the_allowed_signers_line_and_its_fingerprint_are_security_mds():
    (line,) = re.findall(r"^ALLOWED='(.*)'$", BLOCK, re.M)
    assert f"\n{line}\n" in SECURITY
    (fp,) = re.findall(r"SHA256:[A-Za-z0-9+/]{43}", BLOCK)
    assert f"Its fingerprint is `{fp}`" in SECURITY


def test_the_bootstrap_writes_an_update_toml_the_helper_reads(host):
    """The helper's own reader takes what the bootstrap writes."""
    import importlib.util
    import sys

    assert host.run().returncode == 0
    spec = importlib.util.spec_from_file_location("files_host_update_b", HELPER / "update.py")
    upd = importlib.util.module_from_spec(spec)
    sys.modules["files_host_update_b"] = upd
    spec.loader.exec_module(upd)
    config = upd.settings(upd.Paths(prefix=str(host.root)))
    assert (config.host, config.release, config.scratch) == ("files.example.org", "final",
                                                             "zab-scratch")  # fmt: skip
    assert os.stat(host.root / "etc/zab-files/update.toml").st_mode & 0o777 == 0o644


def test_a_session_sshds_log_doesnt_name_changes_nothing(host):
    before = host.keys.read_text()
    done = host.run(login="none")
    assert "stopped: this session logged in with a key sshd's log doesn't name" in done.stdout
    assert host.keys.read_text() == before


def test_the_session_is_found_among_others_by_its_address_and_port(host):
    """#1124's review, B3: sshd's journal holds other sessions: another key from this address
    on a port of which this one's is a prefix, another user on this port, a later login. The
    line of this connection, user, address and port, decides."""
    other = fingerprint(host.other)
    lines = [
        f"Accepted publickey for ubuntu from 10.0.0.9 port 4242 ssh2: ED25519 {host.fp}",
        f"Accepted publickey for ubuntu from 10.0.0.9 port 424 ssh2: ED25519 {other}",
        f"Accepted publickey for root from 10.0.0.9 port 4242 ssh2: ED25519 {other}",
        f"Accepted publickey for ubuntu from 10.0.0.99 port 4242 ssh2: ED25519 {other}",
    ]
    done = host.run(journal="\n".join(lines))
    assert done.returncode == 0, done.stdout + done.stderr


def test_another_keys_login_of_this_connection_stops_whatever_else_the_journal_holds(host):
    """This connection logged in with another key; the dedicated key's login was another
    connection's (a later port): stopped, nothing changed."""
    other = fingerprint(host.other)
    lines = [
        f"Accepted publickey for ubuntu from 10.0.0.9 port 4242 ssh2: ED25519 {other}",
        f"Accepted publickey for ubuntu from 10.0.0.9 port 4243 ssh2: ED25519 {host.fp}",
    ]
    before = host.keys.read_text()
    done = host.run(journal="\n".join(lines))
    assert f"stopped: this session logged in with {other}" in done.stdout
    assert host.keys.read_text() == before


@pytest.mark.parametrize(
    ("fail", "said"),
    [
        ("validate", "the new Caddyfile doesn't validate: Error: adapting config"),
        (
            "restart-caddy",
            "nor restart with the old one, which is back",
        ),
        ("css", "Caddy didn't serve files.css with the new Caddyfile: the old one is back"),
    ],
)
def test_a_caddy_that_fails_keeps_or_gets_back_its_old_file_and_nothing_after_changes(
    host, fail, said
):
    """#1124's review, B1, B3: the old Caddyfile stays, or comes back and Caddy restarts with
    it; the block stops, saying why, before the timer and authorized_keys."""
    old, keys = host.caddyfile.read_text(), host.keys.read_text()
    done = host.run(fail=fail)
    assert done.returncode != 0 and said in done.stdout, done.stdout + done.stderr
    assert host.caddyfile.read_text() == old and host.keys.read_text() == keys
    assert "enable --now zab-files-update.timer" not in (host.root / "calls").read_text()


def test_a_first_helper_run_with_no_status_stops_before_authorized_keys(host):
    keys = host.keys.read_text()
    done = host.run(fail="helper")
    assert "says no ready helper" in done.stdout and host.keys.read_text() == keys


@pytest.mark.parametrize(
    ("phase", "ok"),
    [("refused", True), ("rolled back: cut", True), ("broken", False), ("switching", False)],
)
def test_a_rerun_takes_a_status_whose_last_plan_ended_and_no_broken_one(host, phase, ok):
    """#1132: the helper's run with no request leaves the status as the last plan ended it, so
    a re-run (a new FILES_HOST, say) after a refused plan goes on; a broken helper, or a run
    under way, still stops it before authorized_keys."""
    assert host.run().returncode == 0
    status = host.root / "var/lib/zab-files-update/status/status.json"
    status.write_text(f'{{"version": 1, "plan": "P-3", "phase": "{phase}"}}\n')
    host.keys.write_text(f"{host.other}\n{host.dedicated}\n")
    again = host.run()
    assert (again.returncode == 0) is ok, again.stdout + again.stderr
    if ok:
        assert f'"phase": "{phase}"' in again.stdout
        assert host.keys.read_text() == host.dedicated + "\n"
    else:
        assert "says no ready helper" in again.stdout
        assert host.keys.read_text() == f"{host.other}\n{host.dedicated}\n"


def test_a_last_authorized_keys_line_with_no_newline_is_read(host):
    """#1124's review, N2: the dedicated key, last, with no trailing newline, is found."""
    host.keys.write_text(f"{host.other}\n{host.dedicated}")
    done = host.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert host.keys.read_text() == host.dedicated + "\n"


@pytest.mark.parametrize(
    ("values", "said"),
    [
        ({"SCRATCH": ".."}, "SCRATCH='..'"),
        ({"FILES_HOST": "a..b"}, "FILES_HOST='a..b'"),
        ({"FILES_HOST": "-a.example.org"}, "FILES_HOST='-a.example.org'"),
        ({"REQUEST_URL": "https://admin.example.org/x%22y"}, "REQUEST_URL="),
        ({"PUBLIC_REPO": "https://github.com/Example/zab"}, "PUBLIC_REPO="),
    ],
)
def test_values_are_checked_as_strictly_as_the_helper_checks_them(host, values, said):
    """#1124's review, N3: before anything changes."""
    done = host.run(**values)
    assert done.returncode != 0 and said in done.stdout, done.stdout + done.stderr
    assert not (host.root / "etc/zab-files/update.toml").exists()


def test_an_unreadable_request_url_is_a_warning_naming_it(host):
    """#1124's re-review, N2: a REQUEST_URL that answers nothing is said, not `ok`, since
    update.toml can't change once port 22 is closed; 404, no request served, is `ok`."""
    done = host.run()
    assert "ok: https://admin.example.org/_zab/files-host/request.json answers 404" in done.stdout
    done = host.run(fail="request")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ("warning: https://admin.example.org/_zab/files-host/request.json answers 000, not "
            "404") in done.stdout  # fmt: skip


def test_the_journals_line_is_this_connections_whole_port_and_the_last(host):
    """#1124's re-review, N4: a later login from this address on port 42420 (of which this
    connection's 4242 is a prefix), and an earlier one on this very port (reused), each with
    another key: this connection's line decides."""
    other = fingerprint(host.other)
    lines = [
        f"Accepted publickey for ubuntu from 10.0.0.9 port 4242 ssh2: ED25519 {other}",
        f"Accepted publickey for ubuntu from 10.0.0.9 port 4242 ssh2: ED25519 {host.fp}",
        f"Accepted publickey for ubuntu from 10.0.0.9 port 42420 ssh2: ED25519 {other}",
    ]
    done = host.run(journal="\n".join(lines))
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_rerun_keeps_the_first_runs_backup_of_authorized_keys(host):
    """#1124's re-review, N4: step 8 rewrites once; the backup keeps the keys as they were."""
    before = host.keys.read_text()
    assert host.run().returncode == 0 and host.run().returncode == 0
    backup = host.keys.with_name("authorized_keys.before-bootstrap")
    assert backup.read_text() == before and host.other in backup.read_text()


def test_an_authorized_keys_that_isnt_the_dedicated_key_alone_after_step_8_stops(host):
    """#1124's re-review, N4: step 8's own check, with a `mv` that moves nothing."""
    done = host.run(fail="mv")
    assert "authorized_keys: not the dedicated key alone" in done.stdout, done.stdout + done.stderr


def test_a_rerun_after_caddy_failed_keeps_the_original_caddyfile_as_its_backup(host):
    """#1124's re-review, M2: the first run's backup is the original; a rerun never copies
    another file over it, and the Caddyfile is replaced by a rename, never left half written."""
    old = host.caddyfile.read_text()
    assert host.run(fail="css").returncode != 0
    backup = host.caddyfile.with_name("Caddyfile.before-bootstrap")
    host.caddyfile.write_text("truncated")  # whatever a failure might have left
    assert host.run(fail="css").returncode != 0
    assert backup.read_text() == old and host.caddyfile.read_text() == old
    assert not host.caddyfile.with_name("Caddyfile.new").exists()


def test_a_caddyfile_that_cant_be_renamed_into_place_leaves_no_new_file(host):
    """#1129's review, n2: the trap removes Caddyfile.new as well as the temporary file."""
    old = host.caddyfile.read_text()
    done = host.run(fail="mv-caddy")
    assert "can't be replaced" in done.stdout, done.stdout + done.stderr
    assert host.caddyfile.read_text() == old
    assert not host.caddyfile.with_name("Caddyfile.new").exists()
