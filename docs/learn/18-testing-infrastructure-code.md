# 18 · Testing infrastructure code

## What you will learn

- Why code that changes servers is hard to test, and the test pyramid that answers it
- Test doubles: dummies, stubs, spies, mocks and fakes, and why Outpost prefers fakes
- `FakeHost`: a `Host` that records scripts and answers by regular expression
- `FakeGitea`: a real HTTP server in a thread that speaks enough Gitea and OCI
- Testing order and idempotence: "the seal came first", "the second run sends nothing"
- Running the real shell script against a fake world: fake programs on `PATH`, a fake root
- Integration tests on the lab: containers that boot systemd and accept ssh, and a reboot test
- Testing against the real thing when the spec is not enough (the `NAME_INVALID` story)
- Splitting CI: fast checks on every push, slow ones on `main`

## Why Outpost needs it

Almost everything Outpost does happens on another machine: a bash script sent over ssh, a file written
as root, an HTTP request to Gitea. A test that really did those things would need servers, take half an
hour, and fail when the Wi-Fi drops. A test that did none of them would prove nothing.

So Outpost tests at two levels. The unit suite runs offline in about half a minute and checks what
Outpost *would send*: which scripts, in which order, with which files. The integration suite runs the
real commands against real software (a real Gitea, real Docker Hub, servers in Docker) and checks what
*happened*. Each catches what the other cannot.

## The idea

### The test pyramid

```mermaid
flowchart TB
    e2e["end to end: the whole flow on the lab<br/>few, slow (minutes), need Docker and internet"]
    integ["integration: one real dependency<br/>(real Gitea in a container, real bash with fake programs)"]
    unit["unit: logic with fakes<br/>many, fast (milliseconds), offline"]
    e2e --- integ --- unit
```

Many small fast tests at the bottom, fewer slow broad ones at the top. The bottom tells you *where* a
bug is, within seconds of writing it. The top tells you the parts really work *together*, on real
software, and catches what nobody thought to fake. For infrastructure code the top matters more than
usual, because the hardest bugs live in the behaviour of other software: a kernel table, a registry's
name rule, a daemon that rewrites a file at boot.

### Test doubles

A **test double** stands in for something real during a test. The names (from Gerard Meszaros, made
popular by Martin Fowler) say how much it does:

| double | what it does | example |
|---|---|---|
| dummy | is passed but never used | a `log=lambda *_: None` |
| stub | returns canned answers | "every call to `version()` returns `28.2.0`" |
| spy | a stub that also records how it was called | a list of the scripts it was given |
| mock | is told in advance which calls to expect, and fails the test otherwise | `unittest.mock` with `assert_called_once_with` |
| fake | a working, simpler implementation | an in-memory registry that really stores blobs |

Mocks couple the test to *how* the code does something: rename a method, split one call into two, and
the test fails though the behaviour is the same. Fakes couple the test to *what* happens: the test
looks at the fake's state afterwards ("the blob is stored", "the file was written with mode 0600"). That
makes refactoring cheap, which matters in a codebase that was rewritten for readability. Outpost's
tests use no `unittest.mock` at all; they use fakes, spies, and pytest's `monkeypatch` to put them in
place.

One rule keeps fakes honest: a fake must be a real subtype of what it replaces, with the same
signatures. Otherwise the code under test can call something the fake has and the real thing does not,
and the tests pass for code that cannot run.

### Asserting what was sent, and in which order

When the double records everything, a test can assert on the *sequence*. For infrastructure that is
often the point: "the firewall is up before anything is installed" is a property of order. So is
idempotence, which every setup step promises (chapter [02](02-shell-scripts.md)): run it twice, and the
second run must change nothing. With a spy that is easy to state: clear the record, run again, and
assert the record has no upload, no "create user", no "make token".

### Run the real script against a fake world

A test that only checks the *text* of a shell script misses the bugs in the script. The next level up is
to run the script with real `bash`, but with a fake world around it:

- put a directory first on `PATH` that holds fake `ip`, `curl` or `apt-get` programs, small shell scripts
  that print a canned answer and record what they were called with;
- point the script's paths (`/etc/...`) at a temporary directory that plays the root filesystem.

The shell's own behaviour (`set -u`, `pipefail`, quoting, here-documents) is then tested for real,
offline, in milliseconds.

### Integration tests need machines that behave like machines

A plain container is a poor server: no init system, no sshd, no units, no reboot. A container can be
made to behave like a machine: run systemd as PID 1, give it the cgroup filesystem and the privileges it
wants, install sshd, and log in to it with a key. Then the tool under test talks to it exactly as it
would to a cloud VM, over ssh, from outside. Restarting the container makes systemd start from scratch,
which is the closest thing to a reboot. The limit is the kernel: every container shares the host's, so
kernel modules, the iptables backend and cloud-init are not exercised.

### Test against the real thing when the spec is not enough

Specs describe what *may* happen. Real software is stricter, looser, or simply different. A unit test
that checks a name against the spec proves the name is valid in theory; only a push to the real
registry proves it works. Where a dependency's behaviour matters, put one real instance of it in the
integration suite and test the exact inputs you generate.

### Fast feedback and slow truth in CI

Run the fast suite on every push and every pull request: lint, format, types, unit tests. Run the slow
suite where it pays: on `main`, and on demand. A developer gets an answer in minutes on each change, and
nothing reaches a release without the whole flow passing.

## Where it is in the code

### `FakeHost` in `tests/conftest.py`

[`tests/conftest.py`](../../tests/conftest.py) starts with it:

```python
class FakeHost(Host):
    """Records every script and file instead of touching a server. Answers come from `responses`:
    a list of (regex, stdout) pairs matched against the script, first match wins.

    It is a Host, so it goes wherever a Host does; every method that would start ssh or scp is replaced."""
```

It subclasses the real `Host`, so pyright checks it is used like one ([style](../development/style.md):
"test doubles subclass what they replace"). It records into `scripts`, `files`, `puts` and `gets`. Its
`run` is the heart:

```python
    def run(self, script: str, raise_on_failure: bool = False, timeout: int = 0) -> Result:
        self.scripts.append(script)
        for pattern, stdout in self.responses:
            if re.search(pattern, script, re.S):
                if isinstance(stdout, Result):
                    if raise_on_failure and not stdout.ok:
                        raise CommandFailed(
                            f"[{self.alias}] command failed (exit {stdout.returncode}):\n{stdout.stderr.strip()}",
                            stdout,
                        )
                    return stdout
                return Result(0, stdout, "")
        return Result(0, "", "")
```

A response is either text (success with that stdout) or a full `Result` (to make a script fail). A
failing `Result` raises only when the caller asked for `raise_on_failure`, exactly like the real
`Host.run`. Note the last line: a script that matches no pattern *succeeds with empty output*. That
default keeps tests short, and it is also a trap: a test can pass because the fake said yes to a
question nobody set up. Prefer asserting on what was sent, not only on the outcome.

Every `Host` is made by `AirGappedSystem.host`, so one line puts the fake in every command
([chapter 17](17-python-for-systems-tools.md) explains the context object):

```python
    monkeypatch.setattr(outpost.system, "Host", lambda alias, config_file=None: host)
```

### Order and idempotence: `tests/test_gitea_setup.py`

[`test_setup_installs_everything_in_order`](../../tests/test_gitea_setup.py) checks the files, the
token's scopes, and the order of three steps by their position in `host.scripts`:

```python
    seal = next(i for i, s in enumerate(host.scripts) if s.endswith("outpost-egress seal 'gitea setup'"))
    restart = next(i for i, s in enumerate(host.scripts) if "systemctl restart gitea" in s)
    create_user = next(i for i, s in enumerate(host.scripts) if "admin user create" in s)
    assert restart < create_user < seal
```

`test_setup_is_idempotent` runs setup, changes the fake's answers to those of a server that is now set
up, clears the record, and runs again:

```python
    assert host.puts == []  # binary not re-uploaded
    assert not any("admin user create" in s for s in host.scripts)
    assert not any("generate-access-token" in s for s in host.scripts)
    assert workspace.read_secret("gitea-token") == token_before
```

The same shape proves the seal comes before anything is installed on a node, in
`test_compose_setup_configures_node_then_installs_docker_from_gitea` in
[`tests/test_infra.py`](../../tests/test_infra.py):

```python
    assert seal_index < dns_index < docker_index, (
        "DNS and Docker are installed after the seal, proving they come from Gitea"
    )
```

Because the seal is on first, a node that later installs CoreDNS and Docker can only have got them from
Gitea.

### `FakeGitea`: a real server, in memory

A fake HTTP *client* would test nothing of `http.py`. So the fake is on the other side of a real socket:
the `fake_gitea` fixture starts a `ThreadingHTTPServer` on port 0 (the kernel picks a free port) in a
daemon thread, and the real `Http` and `GiteaClient` talk to it.

```python
@pytest.fixture
def fake_gitea():
    gitea = FakeGitea()
    handler = type("Handler", (_Handler,), {"gitea": gitea})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
```

Its routes are tables of regular expression to answer, split into the ones that need the registry's
Bearer token and the ones that do not, as Gitea's `/v2/` API does: a `/v2/` request without
`Bearer good-token` gets 401 with a `WWW-Authenticate` header, and the client must fetch a token and
retry, as it would against real Gitea (chapter [13](13-container-images.md)). Uploads of the same bytes
a second time get 409, as Gitea answers. It even enforces Gitea's image-name rule, quoted from Gitea's
source:

```python
# Gitea's image name rule below the owner, from go-gitea/gitea v28.2.0 routers/api/packages/container/container.go
GITEA_IMAGE_NAME = re.compile(r"\A[a-z0-9]+([._-][a-z0-9]+)*(/[a-z0-9]+([._-][a-z0-9]+)*)*\Z")
```

With that, [`tests/test_gitea_client.py`](../../tests/test_gitea_client.py) can test a whole upload
over real HTTP. `test_an_image_gitea_already_has_counts_as_already_there` uploads a box twice and checks
the second upload counts `{"uploaded": 0, "exists": 1}`.
`test_pypi_and_npm_uploads_stream_the_file_and_send_it_whole` replaces `Path.read_bytes` with a function
that fails the test, so any code that reads the wheel whole is caught, and then checks the bytes that
arrived are exactly the file's.

[`tests/test_http.py`](../../tests/test_http.py) has its own small server, `busy_server`, which answers
503 to the first request of each method. It proves that a GET is retried and a PUT or POST is not:

```python
@pytest.mark.parametrize("method", ["PUT", "POST"])
def test_writes_are_not_retried_because_the_first_one_may_have_landed(busy_server, no_waiting, method):
```

`no_waiting` replaces `Http._sleep`, so the retry waits take no time.

### Real bash, fake world

- [`tests/test_ssh.py`](../../tests/test_ssh.py) writes a fake `ip` program into `tmp_path`, puts it
  first on `PATH`, and runs `ADDRESS_ON_DEFAULT_ROUTE` with real bash, for a route with a gateway and
  one without.
- `test_token_works_hands_curl_the_header_on_stdin` in
  [`tests/test_gitea_setup.py`](../../tests/test_gitea_setup.py) uses a fake `curl` that saves its
  arguments and its stdin to files, runs the real `token_works` script, and asserts the token is in
  stdin and not in the arguments.
- `run_sources_check` in [`tests/test_infra.py`](../../tests/test_infra.py) rewrites `/etc/` in a
  verification to a temporary root, writes the files the test wants there, and runs the check.

### The lab as the test rig: `tests/integration/`

[`outpost/lab.py`](../../outpost/lab.py) makes the servers. Its
[Dockerfile](../../outpost/templates/lab/Dockerfile) is Ubuntu 24.04 with `systemd`, `openssh-server`,
`iptables` and a few tools, ending in

```
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
```

(`SIGRTMIN+3` is the signal systemd takes as "shut down cleanly".) Each server runs with
`--privileged`, `--cgroupns=host`, `/sys/fs/cgroup` mounted read-write and tmpfs on `/run`, `/run/lock`
and `/tmp`: what systemd needs as PID 1, and what Docker and iptables need inside. The guide's
[lab chapter](../guide/03-lab.md) explains each flag.

[`tests/integration/test_full_flow.py`](../../tests/integration/test_full_flow.py) is the tutorial as
code. A module-scoped fixture runs `outpost init` and `outpost lab up` in `/tmp/outpost-rig`; then numbered
tests run the real commands in order, through `main([...])`, and check the servers over ssh. A few that
show the techniques of this chapter:

- `test_2_gitea_setup` runs setup a second time ("a second run changes nothing and still succeeds")
  and checks the stored token gets **403** from `/api/v1/admin/users`.
- `test_3_upload` uploads twice; the second time everything is already there.
- `test_6_egress_toggle` opens the seal and expects pypi.org to answer, seals it and expects it not to,
  and reads the reason in the server's egress log.
- `test_10_reboot_keeps_the_seal_and_the_apps` runs `docker restart` on `lab-node-1` and `lab-k3s`,
  waits for the units, and checks the seal is back, `verify` passes, and the demo serves again sealed.

[`tests/integration/test_real_gitea.py`](../../tests/integration/test_real_gitea.py) starts
`gitea/gitea:<pinned version>` and a Docker-in-Docker daemon on a private network, and checks real
registry behaviour. `test_generated_image_names_are_accepted_by_gitea` pushes a tiny image under every
kind of name Outpost generates and pulls it back; `test_gitea_rejects_a_double_hyphen` expects
`NAME_INVALID` for `library--python`.

Both files skip unless `OUTPOST_INTEGRATION=1`:

```python
pytestmark = [
    pytest.mark.skipif(os.environ.get("OUTPOST_INTEGRATION") != "1", reason="set OUTPOST_INTEGRATION=1"),
    pytest.mark.integration,
]
```

### CI: `.github/workflows/ci.yml`

[`ci.yml`](../../.github/workflows/ci.yml) has three jobs:

- `unit`, on every push and pull request, for Python 3.11, 3.12 and 3.13: it runs
  [`scripts/check.sh`](../../scripts/check.sh), which is `scripts/format.sh --check`, `ruff check`,
  `pyright` and `pytest -q` (the docs tests included), in that order.
- `package`: builds the wheel, installs it, runs `outpost --version` and `outpost init`, and checks a
  template file landed. That catches a file missing from `package-data`, which no test run from the
  source tree can see.
- `integration`, only on a push to `main` or a manual run:

```yaml
    if: github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && github.ref == 'refs/heads/main')
    timeout-minutes: 45
```

  It runs `OUTPOST_INTEGRATION=1 pytest -q tests/integration -x`; `-x` stops at the first failure,
  because the numbered steps build on each other.

### A tour of the unit test files

[`docs/development/testing.md`](../development/testing.md) has the full table. In short:
`test_needs.py`, `test_lockfiles.py`, `test_projects.py` (what goes into the box);
`test_fetch.py`, `test_oci.py`, `test_box.py`, `test_http.py` (getting it); `test_gitea_client.py`,
`test_gitea_setup.py` (Gitea); `test_ssh.py` (the ssh layer); `test_infra.py`, `test_distros.py`,
`test_proxy.py` (nodes and the egress proxy); `test_checks.py`, `test_demo.py` (smoke checks, the demo
and its runner); `test_day_two.py` (backup, restore, upgrade, facts, the report); `test_ui.py`,
`test_status.py` (the dashboard); `test_cli.py`, `test_cli_commands.py`, `test_config.py`,
`test_workspace.py`, `test_lab.py`.

And one that tests the docs: [`tests/test_docs.py`](../../tests/test_docs.py) finds every Markdown
file, removes code blocks, and checks that every relative link points at a file that exists, so moving a
file cannot leave a dead link behind. A second test checks that every page in `docs/` is in the
`mkdocs.yml` navigation. Documentation that is tested stays true longer.

## Try it

On the laptop:

```
.venv/bin/python -m pytest -q                                    # the unit suite; integration tests show as skipped
.venv/bin/python -m pytest -q tests/test_gitea_setup.py -v       # order, idempotence, secrets off command lines
.venv/bin/python -m pytest -q tests/test_http.py tests/test_gitea_client.py -v   # over real sockets
.venv/bin/python -m pytest -q tests/test_docs.py -k learn        # the links in this course
```

Break something on purpose and watch the right test fail. For example, in
[`outpost/http.py`](../../outpost/http.py) change `RETRIED_METHODS = ("GET", "HEAD")` to
`("GET", "HEAD", "PUT", "POST")` and run `tests/test_http.py`. Undo it.

The lab is the rig the integration suite uses. After `outpost lab up` in a workspace, do by hand what
`test_10` does:

```
ssh -F lab/ssh_config lab-node-1 systemctl is-system-running   # systemd is PID 1: running (or degraded)
docker restart lab-node-1                                       # a "reboot"
ssh -F lab/ssh_config lab-node-1 systemctl list-units --type=service --state=running
```

To run the whole flow (Docker, internet, and a long wait: CI gives it up to 45 minutes):

```
OUTPOST_INTEGRATION=1 OUTPOST_KEEP_RIG=1 .venv/bin/python -m pytest -q tests/integration -x
ssh -F /tmp/outpost-rig/lab/ssh_config lab-node-1      # look around afterwards
```

## What went wrong here

**The lab is the test rig, and the reboot test belongs in the suite.** The reboot test (a container
restart, with systemd starting from scratch) found that a node came back sealed, with CoreDNS, Docker
and k3s up, and unable to resolve the Gitea name: Docker had regenerated `/etc/hosts`. cloud-init does
the same on most cloud images at every boot. The fix was a oneshot unit, `outpost-hosts`, and a
`verify` check that it is enabled (chapter [05](05-files-the-system-rewrites.md)). No unit test could
have found it: the bug was in what *other* software does at boot.

**k3s pods could reach the internet while the host could not.** Found by the demo page's live probe,
not by any host-level check: pod traffic is routed through `FORWARD`, which the first seal did not hook.
And the lab had passed the next fix only because it was re-sealed with k3s already running. The lesson
was that every runtime needs an in-container egress test, run on a fresh node.

**`NAME_INVALID`: the spec is not the registry.** The first cut joined owner and image as
`pkgs/library--python`. `--` is valid in the OCI distribution spec, and the unit tests checked names
against the spec. Real Gitea rejected it with `NAME_INVALID` at the first push: its rule allows one
separator between alphanumerics. Now `FakeGitea` enforces Gitea's own regular expression, and the
integration suite pushes every generated name into a real Gitea. Check a name against the registry that
will store it, not the spec it claims to follow.

**A check that only looks for what must not be there passes on nothing.** `package sources are gitea
only` looked for apt lines pointing elsewhere. Every apt node had an empty `outpost.list` (the setup
probe used HEAD, which Gitea's Debian `dists/` answers with 405), so there were no foreign lines, and the
check passed. `package index updates offline` ran `apt-get update | tail -3`, which reports `tail`'s
status. The fixes, and the test that pins them (`test_sources_check_fails_without_a_gitea_source`): every
"only X" check needs an "at least one X" half, and a probe should be the request the client will make.
The same thought applies to fakes: `FakeHost` answers "yes, empty" to anything it does not know.

**A test harness kinder than the server.** `run_sources_check` ran the sources check with plain
`bash -c`, without the `pipefail` that `Host.run` adds. On a real node, `/etc/apt/sources.list` is
parked, the first `grep` of `! grep ... | grep -v <gitea>` exits 2, `pipefail` fails the pipeline and
`!` makes it pass with a foreign source next to it; in the test it did not happen. The helper now
runs under `set -o pipefail` and has that case. Run a script in a test the way the server runs it
([design/changes/0008](../../design/changes/0008-verifications-and-report.md)).

## Exercises

1. **Make the fake strict.** Add a `strict=False` argument to `FakeHost`; when it is True, a script that
   matches no response fails the test (`pytest.fail`) instead of succeeding. Turn it on in one test of
   [`tests/test_gitea_setup.py`](../../tests/test_gitea_setup.py) and see which scripts that test never
   set an answer for.
2. **Prove the backup restarts Gitea when tar fails.** Write a test in
   [`tests/test_day_two.py`](../../tests/test_day_two.py) that runs the text of `_archive_on_server`'s
   script with real bash, with fake `systemctl`, `tar` and `gzip` on `PATH` (the fake `tar` exits 1) and
   `/var/tmp` rewritten to `tmp_path`. Assert that the fake `systemctl` was called with `start`.
3. **A retry test for downloads.** `Http.download` retries a 503 from the start. Add a test to
   [`tests/test_http.py`](../../tests/test_http.py) with a server that answers 503 once and then the
   file, and assert that the file is complete and no `.part` file is left.
4. **Find the fake's blind spot.** `FakeGitea._store_once` decides "same package" by the length and the
   first 40 bytes of the body. Write two different packages that the fake would think are the same.
   Does real Gitea decide the same way? What would you change, and which test would show it?
5. **Read CI.** In [`ci.yml`](../../.github/workflows/ci.yml), what runs on a pull request from a fork?
   What would you have to change to run the integration suite on every pull request, and what would it
   cost?

## Further reading

- Martin Fowler, [Mocks Aren't Stubs](https://martinfowler.com/articles/mocksArentStubs.html), and
  [The Practical Test Pyramid](https://martinfowler.com/articles/practical-test-pyramid.html) (Ham Vocke)
- Martin Fowler, [TestDouble](https://martinfowler.com/bliki/TestDouble.html)
- pytest: [fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html) and
  [monkeypatch](https://docs.pytest.org/en/stable/how-to/monkeypatch.html)
- Python: [`http.server`](https://docs.python.org/3/library/http.server.html)
- systemd: [Container Interface](https://systemd.io/CONTAINER_INTERFACE/), what systemd expects when it
  runs as PID 1 in a container
- GitHub Actions: [workflow syntax, `on` and `if`](https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions)
- OCI: [Distribution Specification](https://github.com/opencontainers/distribution-spec/blob/main/spec.md),
  the name grammar Gitea is stricter than
