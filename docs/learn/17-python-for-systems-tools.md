# 17 · Python for systems tools

## What you will learn

- Why a tool that installs servers should depend on almost nothing, and what that choice costs
- Starting other programs with `subprocess`: argument lists instead of shell strings, captured
  output, timeouts, and a program kept running in the background with `Popen`
- Quoting text for a shell that runs somewhere else, with `shlex.quote`
- HTTP with only the standard library: `urllib.request`, `ssl` contexts with a private CA, a fixed
  `Host` header, bodies streamed from disk with a known `Content-Length`, downloads through a `.part` file
- Retries: which requests are safe to send twice (idempotency), and how long to wait (backoff)
- `dataclasses` (frozen ones too), `functools.cached_property`, `pathlib`
- Logging with one logger per module and `%s` arguments
- Error hierarchies, and turning errors into exit codes at one place
- The context-object pattern (`AirGappedSystem`), layers, and one idea per file

## Why Outpost needs it

Outpost runs on a laptop and drives servers that have nothing on them yet. It starts `ssh`, `scp`,
`docker` and `openssl`. It talks HTTPS to Gitea through an ssh tunnel, with a certificate authority
that it made itself. It uploads files of several gigabytes and downloads thousands more. Any of that
can fail half way, and the person at the keyboard needs to know which part failed and what to do.

Doing all that with the standard library and one dependency (PyYAML) is possible, but only if you know
the standard library well. This chapter goes through the parts Outpost leans on, one by one, with the
code where each is used.

## The idea

### Few dependencies, on purpose

`pyproject.toml` lists one runtime dependency:

```toml
requires-python = ">=3.11"
dependencies = ["pyyaml>=6.0"]
```

Every dependency you add is code you did not read, running with your rights, on the machine that holds
your private keys (chapter [20](20-security.md) calls this the supply chain). It is also something
that must install on every laptop: a pinned `requests` can clash with the version another tool on the
same machine wants. A tool that builds air-gapped systems has a further reason: people often run it on
machines where installing packages is hard.

The cost is real. Without `requests` you write your own retry loop, your own multipart body, your own
`Authorization` header. Without `paramiko` you start the `ssh` program and read its exit status. Without
`cryptography` you call `openssl` on the command line ([`pki.py`](../../outpost/pki.py)). Each of those
is a few dozen lines that you own and must test. Outpost pays that price, and keeps those lines in a
handful of files ([`http.py`](../../outpost/http.py), [`ssh/`](../../outpost/ssh/__init__.py),
[`pki.py`](../../outpost/pki.py)) so that the rest of the code never sees the details.

### Starting programs: `subprocess.run`

`subprocess.run` starts a program, waits for it, and returns a `CompletedProcess` with its exit status
and, if you asked, what it printed.

```python
import subprocess

done = subprocess.run(["ls", "-l", "/tmp/my folder"], capture_output=True, text=True)
done.returncode   # 0 when it worked
done.stdout       # what it printed, as str because text=True
```

Pass the command as a **list**. Each item becomes one argument of the new program exactly as written:
no shell reads it, so spaces, quotes, `$` and `;` mean nothing special. The other form,
`subprocess.run("ls -l /tmp/my folder", shell=True)`, hands one string to `/bin/sh -c`, which splits it
at spaces (so `my` and `folder` become two arguments) and runs anything after a `;`. With text that came
from a user or a file, that is how a command injection happens. Outpost never uses `shell=True`.

The other arguments that matter:

- `capture_output=True` connects the child's stdout and stderr to pipes and reads both to the end.
  Without it the child writes to your terminal.
- `input=b"..."` sends bytes to the child's stdin and then closes it.
- `text=True` decodes the output as text. Without it you get `bytes`, which is safer when the output
  may not be valid UTF-8; you decode it yourself with `errors="replace"`.
- `check=True` raises `CalledProcessError` when the exit status is not 0.
- `timeout=60` kills the child if it has not finished after 60 seconds, waits for it, and raises
  `subprocess.TimeoutExpired`. Note that this is an exception of its own, a `SubprocessError`, not an
  `OSError` and not a `RuntimeError`.

### A program that keeps running: `Popen`

`run` waits. When you need a program to run *while* your code does something else, start it with
`Popen`, which returns at once:

```python
proc = subprocess.Popen(["ssh", "-N", "-L", "8443:127.0.0.1:443", "gitea-1"], stderr=subprocess.PIPE)
proc.poll()        # None while it runs, else its exit status
proc.terminate()   # SIGTERM: please stop
proc.wait(5)       # wait up to 5 s; raises TimeoutExpired if it did not stop
proc.kill()        # SIGKILL: stop now
```

Two traps. First, a child you start is yours to stop: if your code raises before it calls `terminate`,
the child keeps running. A `with` block (a context manager) makes the cleanup certain. Second, a pipe
has a small buffer (64 KiB on Linux). A child that writes more than that to a pipe nobody reads blocks
for ever. `run` avoids this by reading both pipes at once (`communicate`); with `Popen` and `PIPE` you
must either read, or be sure the child writes little.

### Quoting for a shell somewhere else: `shlex.quote`

ssh has a surprise: it does not pass your arguments to the server one by one. It joins them with spaces
into one string, and the server's shell splits that string again. So the list form protects you on the
laptop, and you still need quoting for the shell on the other side.

`shlex.quote` returns a string that a POSIX shell reads back as exactly one word, whatever it contains:

```python
>>> import shlex
>>> shlex.quote("/srv/my file")
"'/srv/my file'"
>>> shlex.quote("it's")
'\'it\'"\'"\'s\''
>>> shlex.quote("plain")
'plain'
```

Single quotes turn off every special character; a single quote inside is written as `'"'"'` (close the
quotes, a double-quoted `'`, open again). Quote every value you put into a shell command. Chapter
[02](02-shell-scripts.md) has more on quoting.

### HTTP with `urllib.request`

`urllib.request` can do everything an HTTP client needs, with a little work. A request is a `Request`
object; an *opener* sends it.

```python
import ssl, urllib.request

ctx = ssl.create_default_context()           # verify certificates and names, trust the system's CAs
ctx.load_verify_locations("pki/ca.crt")      # ... and this CA as well
opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
req = urllib.request.Request("https://gitea.internal/api/v1/version", method="GET")
with opener.open(req, timeout=30) as resp:
    print(resp.status, resp.read())
```

Things to know:

- **Error statuses raise.** A 404 or 500 comes out as `urllib.error.HTTPError`, which is also a
  response: it has `.code`, `.headers` and `.read()`. A wrapper that wants "a status is just a status"
  catches it and reads it.
- **The timeout is per socket operation**, not for the whole request. `timeout=120` means "give up if
  the server is silent for 120 seconds", so a slow but steady download of an hour is fine.
- **An SSL context decides trust.** `create_default_context()` requires a valid certificate chain and a
  name in the certificate that matches the URL. `load_verify_locations` adds a CA, here your own private
  one (chapter [10](10-tls-and-pki.md)). `ctx.check_hostname = False` keeps the chain check and drops the
  name check. That is only safe when something else already proved you reached the right server.
- **The `Host` header names the site.** urllib sets it from the URL. To reach a server by another route
  (an ssh tunnel on `127.0.0.1`) and still ask for the right site, set it yourself.
  `add_unredirected_header` sets a header that is not carried over to a redirect target.
- **`build_opener` adds a proxy handler you did not ask for.** Unless you pass your own `ProxyHandler`,
  it adds one that reads `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` from the environment. That is what
  you want for the internet, and wrong for a tunnel on `127.0.0.1`: without `NO_PROXY`, urllib sends
  that request to the proxy too. `Http` in [`http.py`](../../outpost/http.py) passes
  `ProxyHandler({})` (no proxies at all) when its base is this machine:

  ```python
        handlers: list[urllib.request.BaseHandler] = [urllib.request.HTTPSHandler(context=ctx)]
        if _is_this_machine(self.base):
            # No proxy: the laptop's HTTPS_PROXY cannot reach an ssh tunnel on this machine. Any other
            # base keeps urllib's default ProxyHandler, which reads HTTP(S)_PROXY and NO_PROXY.
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)
  ```
- **An object you share is state you share.** `GiteaClient` hands its `Http` to many helpers. The
  container registry sets `http.bearer` on the `Http` it gets, and a bearer token wins over Basic
  auth, so the registry gets a copy (`copy.copy(self.http)` in
  [`gitea/packages.py`](../../outpost/gitea/packages.py)); otherwise every API call after an image push
  would carry the registry's token.
- **A body can be bytes, a file object or an iterable of bytes.** Bytes get a `Content-Length`. For a
  file or an iterable urllib cannot know the length; if you do not give one it sends the body with
  `Transfer-Encoding: chunked`, which some servers refuse. Give the length and the body is streamed as
  it is read, so a 4 GB file never sits in memory.

### Downloads that never look finished when they are not

Write a download to `name.part`, check it, then rename it to `name`. A rename on the same filesystem
is atomic: anyone looking sees the old state or the new one, never half a file. A crash, a Ctrl-C or a
dropped connection leaves a `.part` file, which no later step mistakes for a finished download.
`Path.replace` is that rename.

### Retries and idempotency

Networks fail for a moment: a connection resets, a proxy answers 502, a registry says 429 (too many
requests) or 503 (busy). Trying again a second later usually works. But whether it is *safe* to try
again depends on the request.

HTTP calls a method **safe** when it does not change anything (GET, HEAD) and **idempotent** when
sending it twice has the same effect as sending it once (the safe ones, plus PUT and DELETE; see
RFC 9110, section 9.2). POST is neither: two POSTs to a "create" endpoint can create two things.

The hard case is a failure *after* the request left. A 500, a timeout or a reset connection does not
tell you whether the server did the work. For a GET that does not matter. For a write it does: the
upload may have landed. The RFC says PUT is idempotent, but a real registry may answer the second PUT
with 409 Conflict, or a 404 because the upload session of the first one is gone. A conservative client
retries reads only and lets the *command* be idempotent instead: run it again, and it notices what is
already there.

**Backoff** is how long to wait between tries. Waiting longer each time (1, 3, 9 seconds: exponential
backoff) gives a busy server room to recover instead of hammering it. Big systems add **jitter**, a
random part of the wait, so a thousand clients that failed together do not retry together. And a
server that sends `Retry-After` is telling you the wait it wants.

### Small Python tools that carry weight

- **`@dataclass`** writes `__init__`, `__repr__` and `__eq__` from the field list.
  `@dataclass(frozen=True)` also forbids assignment after creation (`FrozenInstanceError`) and makes the
  object hashable, so it can be a dict key. Use it for values: things defined by their fields.
- **`functools.cached_property`** runs a method on first access and stores the result on the object;
  later accesses read the stored value. Good for something expensive or something that may fail, read
  only when needed.
- **`pathlib.Path`**: `box / "pypi" / name`, `path.with_name(...)`, `path.read_text()`,
  `path.mkdir(parents=True, exist_ok=True)`, `path.stat().st_size`. Paths as objects, not strings to
  glue.
- **`logging`**: `logger = logging.getLogger(__name__)` gives each module a logger named after it
  (`outpost.ssh.host`), and names form a tree, so configuring `outpost.ssh` covers every logger below it.
  Write `logger.debug("%s took %.1fs", label, seconds)`, not an f-string: the text is only built if
  the message is shown, and tools that group log lines can group by the template. A library logs; it
  never configures handlers. If nobody configures logging, Python shows only WARNING and above.

### Errors and exit codes

A program's exit status is its one-number answer: 0 is success, anything else is failure. Conventions:
2 for "you used it wrong" (argparse uses it), and 128 + N for "killed by signal N", so Ctrl-C (SIGINT,
2) is 130.

Inside the program, give each package a small tree of exceptions with one base class. A caller that
wants "anything from ssh" catches the base; one that cares about a single case catches that subclass.
Then turn exceptions into exit codes in exactly one place, the entry point, so every command behaves
the same: one line `error: ...` for the failures you expect, and a full traceback only for real bugs.

### A context object and layers

Many functions need the same handful of things: the workspace folder, the parsed config, the secrets, a
way to reach each server. Passing five arguments through ten functions is noise, and a module-level
global is hidden coupling that tests have to undo. The middle way is one **context object** that holds
them, made once per command and passed down. It holds and reads; it decides nothing, so it stays small.

**Layers** keep a codebase readable as it grows: a module may import from its own layer and the layers
below, never above. Then the low layers (ssh, HTTP) can be read, tested and reused without the rest,
and import cycles cannot form.

## Where it is in the code

### `ssh/host.py`: the two places that start programs

Every `Host` method ends up in [`_run_with_ssh`](../../outpost/ssh/host.py) or `_copy_with_scp`:

```python
        try:
            completed = subprocess.run(
                ["ssh", *ssh_options(self.connect_timeout, self.config_file), self.alias, wrap_with_markers(command)],
                input=stdin,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            logger.debug("[%s] %s: timed out after %ds", self.alias, label, timeout)
            raise Unreachable(
                f"[{self.alias}] `{label}` did not finish within {timeout}s; the server may be overloaded or "
                "the connection hung. Run it again, or log in and look."
            ) from None
```

A list, so the laptop's shell never sees it. `TimeoutExpired` is caught right there and becomes the
package's own `Unreachable`, so callers that catch `SshError` (and `main()`, which prints it as one
line) see it; `_copy_with_scp` does the same with `CommandFailed`. The script goes on stdin
(`input=`), so it can be any size and contain any quote. The output is captured as bytes and decoded with `errors="replace"`
([`markers.py`](../../outpost/ssh/markers.py)'s `decode`), because a server can print anything. The
remote command, `wrap_with_markers(command)`, is one string that the server's shell will parse: that
is the ssh "joined with spaces" rule from above, and why `write()` quotes what it builds:

```python
        result = self._run_with_ssh(
            f"bash -c {shlex.quote(save_stdin_to_file)}", content_on_stdin, label=f"write {path}"
        )
```

The options every call gets are in [`options.py`](../../outpost/ssh/options.py): `BatchMode=yes`
(never prompt), `ConnectTimeout`, `LogLevel=ERROR`. Chapter [01](01-ssh.md) explains the markers that
tell "ssh failed" from "the command failed".

### `ssh/tunnel.py`: `Popen` inside a context manager

[`Tunnel`](../../outpost/ssh/tunnel.py) keeps `ssh -N -L` running for the length of a `with` block:

```python
    def __exit__(self, *_exception) -> None:
        """Close the tunnel when the `with` block ends, even if it ended with an error."""
        self._close()
```

and `_close` is the terminate, wait, kill sequence:

```python
        if self._ssh and not self._ssh_exited():
            self._ssh.terminate()
            try:
                self._ssh.wait(5)
            except subprocess.TimeoutExpired:
                self._ssh.kill()
```

Its stderr is a pipe that nobody reads while the tunnel runs. That is safe only because
`LogLevel=ERROR` keeps ssh nearly silent; it is read once, if ssh exits early, to say why.

`_free_local_port` binds port 0, which makes the kernel pick a free port, then lets it go for ssh. The
docstring admits the race (something could take the port in between) and why it is acceptable.

### `fetch/in_container.py`: a seam for tests

```python
    proc = run(command, capture_output=True, text=True)
```

`run` is a parameter whose default is `subprocess.run`. Tests pass a function that records the command
instead of starting Docker. That is dependency injection without a framework: a default argument.
[`fetch/pypi.py`](../../outpost/fetch/pypi.py) does the same.

### `http.py`: urllib, made pleasant

[`Http.__init__`](../../outpost/http.py) builds the SSL context once:

```python
        ctx = ssl.create_default_context()
        if ca_file:
            ctx.load_verify_locations(str(ca_file))
        if not verify_hostname:
            ctx.check_hostname = False  # the ssh tunnel already authenticated the server
```

[`gitea/connect.py`](../../outpost/gitea/connect.py) is the one caller that turns the name check off,
and sets the `Host` header:

```python
        http = Http(
            f"https://127.0.0.1:{tunnel.port}",
            ca_file=system.workspace.ca_cert,
            verify_hostname=False,  # the tunnel already reached the right server
            host_header=gitea.name,
            basic=(gitea.user, token),
        )
```

The URL is `127.0.0.1`, and Gitea's certificate names `gitea.internal` and the server's address, so the
name check would fail. The chain is still checked against your CA, and ssh already authenticated the
server by its host key. The `Host` header makes Gitea see its own name, as it would from a node.

`_send` gives a streamed body its length:

```python
        if isinstance(data, StreamedBody):
            size = {"Content-Length": str(data.size)}  # urllib sends an iterable body only with a known length
            return self._open(self._build_request(method, url, data, {**(headers or {}), **size}))
```

(The comment is a little too strong: without the header urllib would fall back to chunked encoding.
A known length is what registries and the test server expect.)

A `StreamedBody` is a list of pieces: bytes, files, and `Base64File`s. Its `size` adds up the pieces
without reading the files, and iterating it yields chunks. The npm upload needs the tarball base64
encoded *inside* a JSON document, so [`upload_formats.py`](../../outpost/gitea/upload_formats.py) splits
the JSON text around a placeholder and puts a `Base64File` in the middle. The length of base64 text is
known in advance, 4 characters for every 3 bytes, rounded up:

```python
        return 4 * -(-self.path.stat().st_size // 3)  # -(-a // b) rounds the division up
```

and the file is encoded in chunks of 768 KB, a multiple of 3, so no chunk but the last needs padding
and the pieces join into exactly the base64 of the whole file. `test_streamed_body_sends_its_size_and_base64_in_chunks`
in [`tests/test_gitea_client.py`](../../tests/test_gitea_client.py) proves it for lengths 0 to 7.

### Retries in `http.py`

The rule is at the top of the file:

```python
RETRY_WAIT = (1, 3, 9)  # seconds before each retry
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRIED_METHODS = ("GET", "HEAD")  # reads only: a write that failed may still have landed
```

`request()` loops over `len(RETRY_WAIT) + 1` attempts. A network error on a write is raised at once
(`if not retried or attempt == len(RETRY_WAIT): raise`); a retryable status on a read waits and loops.
Each retry is said on stderr (`_retry`), because a tool that silently waits nine seconds looks hung.
`_sleep = staticmethod(time.sleep)  # tests replace it` lets the tests run without waiting.

Writes are made safe one level up. [`upload_outcome`](../../outpost/gitea/upload_formats.py) treats
"already there" as success:

```python
    if response.status == 409 or (response.status == 400 and "exist" in response.text.lower()):
        return EXISTS
```

so `outpost upload` can simply be run again after a failure, and the second run uploads only what is
missing.

`download()` streams to `dest.part` while it computes the sha256. It removes the part when the request
fails or the sha256 is wrong, and renames only at the end:

```python
        part.replace(dest)
```

### Dataclasses, `cached_property`, logging

- [`ssh/errors.py`](../../outpost/ssh/errors.py): `Result` is a plain `@dataclass` with an `ok`
  property. [`fetch/in_container.py`](../../outpost/fetch/in_container.py)'s `OsPackageRecipe` and
  [`http.py`](../../outpost/http.py)'s `Base64File` are frozen: values that never change.
- [`system.py`](../../outpost/system.py) reads `mirrors.yml` with `cached_property`, and its docstring
  says why: "only needs and fetch use it, so a broken mirrors.yml does not stop the other commands."
- Five modules have a logger: `ssh/host.py`, `http.py`, `pki.py`, `fetch/in_container.py`,
  `fetch/pypi.py`. Each logs every call to the outside world with how it ended and how long it took:
  `logger.debug("[%s] %s: command exit %d (%.1fs)", self.alias, label, code, seconds)`. Outpost
  itself never configures logging, so these lines are invisible unless you turn them on (Try it shows
  how). User-facing output goes through `say()` in [`cli/output.py`](../../outpost/cli/output.py).

### Errors and exit codes: `cli/main.py`

The tree for ssh is in the docstring of [`ssh/errors.py`](../../outpost/ssh/errors.py):

```
SshError                 base class: `except SshError` catches both below
├── Unreachable          ssh failed: the command did not run, or did not finish
└── CommandFailed        the command ran and failed; `.result` has its output
```

[`cli/main.py`](../../outpost/cli/main.py) is the one place errors become exit codes:

```python
EXPECTED_ERRORS = (ConfigError, RuntimeError, SshError, HttpError, ValueError)  # printed as one line, exit 1


def main(argv: list[str] | None = None) -> int:
    """Run one outpost command. Returns its exit code."""
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except EXPECTED_ERRORS as e:
        say_error(str(e))
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
```

Anything else (a `TypeError`, a `KeyError`) is a bug, and gets a traceback on purpose. Error messages
say which server and what to do: `f"[{self.alias}] could not detect an IP address; set it in servers.yml"`.

### The context object: `system.py`

[`AirGappedSystem`](../../outpost/system.py) is made once per command with
`AirGappedSystem.load(args.dir)` and passed down. It holds the workspace, `servers.yml`, the chosen ssh
config file and the CPU type, reads state and secrets from disk on every call, and makes each `Host`
once:

```python
    def host(self, alias: str) -> Host:
        """The Host for an ssh alias, made on first use and then kept. It uses the system's ssh config file."""
        if alias not in self._hosts:
            self._hosts[alias] = Host(alias, config_file=self.ssh_config)
        return self._hosts[alias]
```

Because every `Host` comes from here, a test replaces `outpost.system.Host` once and every command gets
a fake (chapter [18](18-testing-infrastructure-code.md)). The docstring of
[`ssh/options.py`](../../outpost/ssh/options.py) states the rule: "The chosen file is never kept in a
global."

### One idea per file, and layers

[`docs/development/style.md`](../development/style.md) asks for one idea per file, and a package with a
map in its `__init__.py` when a module grows several. `outpost/ssh/` is the model: `host.py`,
`tunnel.py`, `options.py`, `markers.py`, `commands.py`, `errors.py`, `permissions.py`, and an
`__init__.py` that lists them and re-exports the public names with `__all__`.

The layers were set in the cleanup ([`design/history/0001-cleanup-target-map.md`](../../design/history/0001-cleanup-target-map.md)):
`ssh`, `http`, `versions`, `workspace`, `config` at the bottom; then `system`, `fetch`, `hosts`, `egress`
and the like; then `gitea`; then `infra`, `checks`, `demo`; and `cli`, `ui`, `report` on top. A test
holds one boundary in place: `test_gitea_and_the_layer_below_do_not_load_infra` in
[`tests/test_infra.py`](../../tests/test_infra.py) imports `outpost.gitea` in a fresh Python and checks
that no `outpost.infra` module was loaded.

## Try it

On the laptop:

```
.venv/bin/python -m pytest -q tests/test_http.py -v                 # retries for reads only; streamed bodies
.venv/bin/python -m pytest -q tests/test_gitea_client.py -k stream -v
.venv/bin/python -m pytest -q tests/test_http.py --log-cli-level=DEBUG   # the outpost.http DEBUG lines
```

Quoting, in a Python shell:

```
.venv/bin/python -c "import shlex; print(shlex.quote(\"it's a file\"))"
```

Against the lab (in a workspace where `outpost lab up` ran), turn on the DEBUG logs for one command and
watch every ssh call with its exit status and time:

```
outpost --debug hosts --refresh          # or: OUTPOST_DEBUG=1 outpost hosts --refresh
```

`show_debug_logs` in [`cli/output.py`](../../outpost/cli/output.py) is all it takes: one
`StreamHandler` on the `outpost` logger, so the modules' `logging.getLogger(__name__)` loggers
(`outpost.ssh.host`, `outpost.http`, ...) pass their lines up to it.

See the tunnel the API rides on. While `outpost upload` runs in one terminal, in another:

```
ps -ef | grep 'ssh -N'
```

You will see `ssh -N -o ExitOnForwardFailure=yes ... -L 127.0.0.1:<port>:127.0.0.1:443 lab-gitea`.

## What went wrong here

**Tokens outlive servers.** `secrets/gitea-token` is a file on the laptop; the server it belongs to can
be recreated under it. After `lab down` and `lab up`, every API call failed with 401. The fix is in
[`gitea/setup/admin.py`](../../outpost/gitea/setup/admin.py): `ensure_api_token` asks the server
whether the stored token works (`token_works`) and makes a new one if not. The general lesson for a
tool's own state: anything you store about a server must be checkable against the server.

**`.format()` and workflow files do not mix.** A Gitea Actions workflow is full of `${{ secrets.X }}`.
Python's `str.format` reads `{` and `}` as its own fields, so a template formatted with it breaks or
raises. The workflow generator uses plain `str.replace` on named placeholders. Pick the templating that
cannot collide with the syntax of the file you generate.

**Translate errors, do not hide them.** [`ui/explain.py`](../../outpost/ui/explain.py) has a table of
regular expressions that map the failures people hit in the first week ("Permission denied (publickey",
"sudo: a password is required") to a sentence and a fix. The full log stays one click away. A friendly
message on top of the raw one helps; a friendly message *instead of* it makes the next unknown failure
impossible to debug.

## Exercises

1. **A timeout is not a traceback.** `_run_with_ssh` once let `subprocess.TimeoutExpired` escape,
   so a hung script ended `outpost` with a traceback (fixed in
   [design/changes/0009](../../design/changes/0009-cli-errors-and-supply-chain.md)). Read
   `test_a_hung_ssh_command_is_unreachable_with_the_label_and_timeout` in
   [`tests/test_ssh.py`](../../tests/test_ssh.py): how does it make ssh "hang" without a server?
   Then find another `subprocess.run` with `timeout=` in `outpost/` and check that its
   `TimeoutExpired` is handled.
2. **Honour `Retry-After`.** When a 429 or 503 carries `Retry-After: <seconds>`, wait that long
   (capped at, say, 30 seconds) instead of `RETRY_WAIT[attempt]`. Add a test to
   [`tests/test_http.py`](../../tests/test_http.py) whose server sends the header, with `_sleep`
   replaced by a function that records what it was asked to wait.
3. **Add jitter.** Make each wait a random value between half and all of `RETRY_WAIT[attempt]`. How
   would you test code that uses randomness? (Hint: pass the random source in, as `_sleep` is.)
4. **Atomic state files.** `Workspace.write_state` in [`workspace.py`](../../outpost/workspace.py)
   writes `state/<name>.json` in place, so a crash mid-write leaves broken JSON. (`record_facts` in
   [`hosts/cache.py`](../../outpost/hosts/cache.py) does the same for `state/hosts/`, which is why
   `cached_facts` skips a file that does not read as JSON.) Write to a `.part` file and `replace` it,
   like `download` does. Add a test to [`tests/test_workspace.py`](../../tests/test_workspace.py) that
   no `.part` file is left behind.
5. **Read, do not change.** Find every `subprocess.run` in `outpost/` (`grep -rn "subprocess.run"
   outpost`). Which ones have no timeout? For each, decide whether a hang is possible and what the user
   would see.

## Further reading

- Python: [`subprocess`](https://docs.python.org/3/library/subprocess.html), including "Security
  Considerations" and the note on `Popen.communicate`
- Python: [`shlex.quote`](https://docs.python.org/3/library/shlex.html#shlex.quote)
- Python: [`urllib.request`](https://docs.python.org/3/library/urllib.request.html) and
  [`ssl`](https://docs.python.org/3/library/ssl.html) (read "Security considerations")
- Python: [`dataclasses`](https://docs.python.org/3/library/dataclasses.html),
  [`functools.cached_property`](https://docs.python.org/3/library/functools.html#functools.cached_property),
  [`pathlib`](https://docs.python.org/3/library/pathlib.html)
- Python: [Logging HOWTO](https://docs.python.org/3/howto/logging.html), especially "Configuring
  Logging for a Library"
- [RFC 9110, section 9.2: safe and idempotent methods](https://www.rfc-editor.org/rfc/rfc9110#section-9.2.2)
- AWS Architecture Blog: [Exponential Backoff And Jitter](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)
- OWASP: [OS Command Injection Defense Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/OS_Command_Injection_Defense_Cheat_Sheet.html)
