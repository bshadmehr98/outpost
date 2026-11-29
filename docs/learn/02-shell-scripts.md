# 02 · Shell scripts that run on servers

## What you will learn

- What a shell is, and the three ways to hand bash a script: a file, `bash -c`, `bash -s`
- Exit status, and joining commands with `&&`, `||`, `;` and `!`
- `set -e`, `set -u` and `set -o pipefail`: what each one does, and where `set -e` does nothing
- Pipelines and their exit status: `PIPESTATUS`, and how `grep -q` can kill the writer with SIGPIPE
- Quoting: single quotes, double quotes, `$(...)`, and quoting from Python with `shlex.quote`
- Redirections, `{ ...; }` groups, here-documents and here-strings
- `case`, and `${X:-default}`
- Idempotent scripts: scripts you can run twice

## Why Outpost needs it

Every change Outpost makes on a server is a bash script, sent over ssh (chapter [01](01-ssh.md)) to
`bash -s`. Installing Gitea, sealing a node, writing `/etc/hosts`, every verification of
`outpost infra verify`: all of it is shell. Outpost has no agent on the servers, so the shell *is* the
agent.

That makes shell the most important language in the project after Python, and the one where the most
bugs were found. A script that fails silently, or succeeds when it should fail, is worse than no
script: it reports a working system that is not there. The lessons in "What went wrong here" are
nearly all of that kind.

## The idea

### A shell and its scripts

A **shell** is the program that reads command lines and runs them: it splits the line into words,
expands variables, sets up redirections, starts the programs and waits for them. `bash` is the shell
on almost every Linux server; `sh` is a smaller standard one (on Debian and Ubuntu it is `dash`, on
Alpine it is busybox), which lacks some bash features used below, such as `PIPESTATUS` and `<<<`.
`pipefail` joined the POSIX standard only in 2024, so not every `sh` has it either.

There are three ways to give bash a script:

```
bash script.sh                  # from a file
bash -c 'echo one; echo two'    # from one argument
echo 'echo hi' | bash -s        # from stdin
```

A file that starts with `#!/bin/bash` (the **shebang**) and is executable (`chmod 755`) can also be run
by its path: the kernel reads the first line and starts `/bin/bash` with the file.

### Exit status, and joining commands

Every command ends with an exit status: 0 for success, 1 to 255 for failure. `$?` holds the last one.
The shell has four ways to join commands by that status:

| | runs `b` when | the status of the whole |
|---|---|---|
| `a ; b` | always | `b`'s |
| `a && b` | `a` succeeded | the last one that ran |
| `a \|\| b` | `a` failed | the last one that ran |
| `! a` | (one command) | the opposite of `a`'s |

So `id git || useradd git` means "make the user unless it exists", and `! grep -q x file` means
"succeed when the file has no x". `if`, `while` and `until` test a command's status, not a value:
`if grep -q x file; then ...` is the normal form.

### `set -e`, `set -u`, `set -o pipefail`

By default bash carries on after a failure. Line 1 fails, line 2 runs anyway, perhaps on the result of
line 1 that is not there. Three options change that, and most server scripts should start with them:

- `set -e` (**errexit**): stop the script as soon as a command fails.
- `set -u` (**nounset**): stop when a variable that was never set is used. A typo in a name then
  fails instead of expanding to nothing (`rm -rf "$DIR/"` with an unset `DIR` is the classic
  disaster).
- `set -o pipefail`: a pipeline fails when *any* of its commands fails, not only the last. See below.

`set -e` has exceptions you must know, because they are where scripts go wrong. It does **not** stop
the script when the failing command:

- is tested by `if`, `while` or `until`;
- is anywhere in an `&&` or `||` list except the last command;
- is preceded by `!`.

And the exception spreads *inward*: a function or a `{ ...; }` group called in such a place runs with
`set -e` switched off inside it. Try this:

```
bash -c 'set -e; f() { false; echo "still running"; }; f || true'
```

It prints `still running`. `f || true` is a tested position, so `false` inside `f` stops nothing.

For a variable that may rightly be unset, two forms keep `set -u` from stopping the script:
`${X:-}` gives an empty string when `X` is unset, and `${X:-default}` gives `default`.

### Pipelines

`a | b` connects `a`'s stdout to `b`'s stdin, and runs both at the same time. Without `pipefail`, the
pipeline's status is **`b`'s alone**:

```
false | true; echo $?          # 0: false's failure is lost
bash -c 'false | true; echo ${PIPESTATUS[@]}'   # 1 0: each command's status
```

`PIPESTATUS` is a bash array with the status of every command in the last pipeline.

There is a second trap. When the reader of a pipe exits early, the writer's next write fails, and
the kernel sends the writer the signal **SIGPIPE**, which kills it. A program killed by signal N exits
with status 128 + N, and SIGPIPE is 13, so 141. `grep -q` is a reader that exits early on purpose: at
the first match. So:

```
bash -c 'set -o pipefail; { echo match; sleep 0.2; echo more; } | grep -q match; echo $?'
```

prints `141`, not 0. `grep` found what it looked for and exited; the writer's second `echo` hit a
closed pipe and died; and `pipefail` made the writer's death the result. Whether it happens depends on
timing: if the writer finishes before `grep` exits, all is well. That makes it a *flaky* failure, the
worst kind.

### Quoting

The shell splits a line into words at spaces, and expands `$VAR`, `$(command)`, `*` and `~` before it
runs anything. Quotes control that:

- `'single quotes'`: nothing inside is special. `'$HOME'` is the five characters `$HOME`. A single
  quote cannot appear inside, not even escaped.
- `"double quotes"`: one word, but `$VAR`, `$(...)` and backquotes are still expanded. Use them around
  every variable: `"$f"`, so a file name with a space stays one word.
- `$(command)`: run the command and put its stdout in place (**command substitution**), with the
  trailing newlines removed.

When a program builds a command line for a shell, it must quote every value it puts in, or a value
with a space, a quote or `$(...)` changes the command. In Python, `shlex.quote(value)` returns the
value as one safe shell word: it wraps it in single quotes and writes each `'` inside as `'"'"'`
(a value made only of safe characters, such as `abc`, it leaves as it is). That is how Outpost writes
values into scripts.

### Redirections, groups and here-documents

- `> file` sends stdout to a file (emptying it first), `>> file` appends, `< file` reads stdin from it.
- `2> file` is the same for stderr; `2>/dev/null` throws errors away; `2>&1` sends stderr where stdout
  goes; `>&2` prints to stderr.
- `{ a; b; } > file` runs both commands with one redirection. The spaces and the last `;` are
  required. `( a; b )` does the same in a **subshell**, a copy of the shell: an `exit` or a `cd` inside
  stays inside.
- A **here-document** feeds lines of the script itself to a command's stdin:

  ```
  cat <<'END'
  $HOME is not expanded here, because the word END is quoted
  END
  ```

  With an unquoted delimiter (`<<END`) the lines are expanded like double quotes; with a quoted one
  (`<<'END'`) they are taken as they are.
- A **here-string**, `cmd <<<"text"`, feeds one string to stdin (bash only).

### `case`

`case` matches a word against shell patterns, and runs the first branch that fits:

```
case " $ID $ID_LIKE " in
  *alpine*) echo apk ;;
  *rhel*|*fedora*) echo rpm ;;
  *) echo apt ;;
esac
```

The spaces around the word let a pattern match one whole entry of a list. Its status is the status of
the branch that ran.

### Idempotent scripts

A script is **idempotent** when running it twice leaves the same result as running it once, and the
second run does not fail. Setup scripts must be, because people re-run them: after a failure halfway,
after changing a setting, by habit. The patterns:

| not idempotent | idempotent |
|---|---|
| `mkdir /etc/outpost` | `mkdir -p /etc/outpost` |
| `useradd git` | `id git >/dev/null 2>&1 \|\| useradd ...` |
| `echo '10.0.0.5 gitea' >> /etc/hosts` | `grep -q ' gitea$' /etc/hosts \|\| echo ... >> /etc/hosts` |
| `iptables -I OUTPUT 1 -j OUTPOST` | check first with `-C`, insert only if missing |
| `cmd` that fails if done already | `cmd 2>/dev/null \|\| true`, when "done already" is the only failure |

The last one is a sharp tool. `|| true` swallows every failure, not only the expected one.

## Where it is in the code

### Every script starts the same way

[`Host.run`](../../outpost/ssh/host.py) puts the three options on top of every script:

```python
        # set -e: stop at the first failing command. -u: stop on an unset variable.
        # -o pipefail: in `a | b`, fail if `a` fails too, not only `b`.
        script_on_stdin = ("set -euo pipefail\n" + script).encode()
```

So every script in Outpost runs under `-euo pipefail` unless it says otherwise. Two kinds of scripts
do say otherwise, on purpose. The verification script must run every verification even after one
fails, so [`verification_script`](../../outpost/infra/verify.py) starts with `set +e`. And the
diagnosis scripts of the egress proxy, which only read and must report everything, begin with
`KEEP_GOING = "set +e +o pipefail\n"` ([`diagnose.py`](../../outpost/infra/proxy/diagnose.py)).
`set -u` stays on in both.

### One verification, one line

From [`verify.py`](../../outpost/infra/verify.py):

```python
        lines.append(
            f"out=$( ( {command} ) 2>&1 ); rc=$?; "
            f'if [ $rc -eq 0 ]; then echo "{MARKER}|{name}|OK|$(echo "$out" | tail -1)"; '
            f'else echo "{MARKER}|{name}|FAIL|$(echo "$out" | tail -1)"; fi'
        )
```

Read it from the inside out. `( {command} )` groups the whole verification, which may be several
commands joined with `;`, `&&` or `|`, so that `2>&1` merges the errors of all of them into the
output, not only the last one's. `out=$(...)` keeps all of it. Command substitution runs in a
subshell of its own, so an `exit` in a verification ends only that subshell, not the script.
`rc=$?` saves the status *immediately*, before any other command overwrites `$?`. Then one line is
printed, `CHECK|name|OK|last line of output`, which Python reads back with `parse_verifications`.

### Reading `/etc/os-release` under `set -u`

```python
    return (
        '. /etc/os-release 2>/dev/null; case " ${ID:-} ${ID_LIKE:-} " in '
        f"*alpine*) {apk} ;; *rhel*|*fedora*|*centos*|*rocky*|*almalinux*) {rpm} ;; *) {apt} ;; esac"
    )
```

`by_family` picks the command for the node's package family. `. file` (the `source` command) runs the
file in the current shell, so its `ID=ubuntu` lines become variables. Debian and Alpine have no
`ID_LIKE` line, and under `set -u` a bare `$ID_LIKE` would stop the script; `${ID_LIKE:-}` makes it
empty instead.

### The tool's own exit status

```python
    index_updates = by_family(
        apt='out=$(apt-get update -qq 2>&1); rc=$?; echo "$out" | tail -3; test $rc -eq 0',
```

The verification "package index updates offline" shows the last three lines of `apt-get update`, but
takes its result from `apt-get`, saved in `rc`, not from `tail`. The comment above it says why: "the
tool's own exit status, not tail's".

### Not `| grep -q`

```python
    return f'grep -qF -- {shlex.quote(text)} <<<"$({command})"'
```

`output_contains` is the fix for the SIGPIPE trap. `$({command})` runs the command to the end and
keeps its whole output; the here-string hands that to `grep` afterwards. Nobody is left writing into a
closed pipe. `-F` takes the text literally (a version like `1.15.0` has dots, which are wildcards in
a regex), `--` ends the options in case the text starts with `-`, and `shlex.quote` makes it one word.
A test, `test_no_verification_pipes_into_grep_q` in [`tests/test_infra.py`](../../tests/test_infra.py),
fails if any version or source verification pipes into `grep -q` again.

### Quoting values from Python

Every value that goes into a script passes through `shlex.quote`. From `register_script` in
[`runner.py`](../../outpost/infra/runner.py):

```python
        f"HOME={RUNNER_HOME} GITEA_RUNNER_REGISTRATION_TOKEN={shlex.quote(registration_token)} "
```

`VAR=value command` sets a variable for that one command only. Here it hands the registration token to
`gitea-runner` in its environment instead of its command line, which `ps` would show to every user;
and since `Host.run` sends the script on stdin, the token is on no command line anywhere.

### Here-documents for secrets

From `token_works` in [`gitea/service.py`](../../outpost/gitea/service.py):

```python
    result = host.run(
        "curl -sk --max-time 5 -o /dev/null -w '%{http_code}' -H @- https://127.0.0.1/api/v1/user "
        f"<<'{TOKEN_HEADER_END}'\nAuthorization: token {token}\n{TOKEN_HEADER_END}"
    )
```

`-H @-` tells curl to read a header from stdin, and the here-document is that stdin. The delimiter is
quoted, so nothing in the token is expanded. `_change_password` in
[`gitea/setup/admin.py`](../../outpost/gitea/setup/admin.py) does the same with a whole curl config
(`-K -`), so neither the old nor the new admin password is on a command line.

### Idempotent, line by line

The node's boot script for `/etc/hosts`, built by `boot_script` in
[`hostsfile.py`](../../outpost/hostsfile.py), adds a line only when it is missing:

```python
    add_line_if_missing = "".join(
        f"grep -q {shlex.quote(f' {n}$')} /etc/hosts || echo {shlex.quote(f'{i} {n}')} >> /etc/hosts\n"
        for i, n in [(ip, name), *extra]
    )
```

And the seal script in [`egress.py`](../../outpost/egress.py) hooks its chain into the firewall once,
however often it runs:

```python
    "hook": 'hook() { $1 -t $2 -C "$3" -j $CHAIN 2>/dev/null || $1 -t $2 -I "$3" 1 -j $CHAIN; }\n'
    'unhook() { while $1 -t $2 -C "$3" -j $CHAIN 2>/dev/null; do $1 -t $2 -D "$3" -j $CHAIN; done; }',
```

`-C` checks whether a rule exists (status 0 or 1), `-I ... 1` inserts it at the top, `-D` deletes one
copy. So `hook` inserts only when the check fails, and `unhook` deletes until no copy is left.
Chapter [08](08-firewall.md) explains the rules themselves.

The seal script is a file on the server, run by systemd at boot, so it starts with its own `set -e`
(not `-u` or `pipefail`). Its comment inside `build_out_chain` shows the other side of `set -e`: a rule
naming a user that does not exist would fail, "and with `set -e` a failed rule at boot would leave the
host unsealed". So that rule is only added after `id -u "$PROXY_USER"` succeeds.

### `pipefail` doing its job

In [`gitea/setup/binary.py`](../../outpost/gitea/setup/binary.py):

```python
INSTALL_GIT = "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git 2>&1 | tail -2 || dnf install -y git"
```

On a RHEL-family server there is no `apt-get`, so it fails with 127 ("command not found"). Without
`pipefail` the pipeline would report `tail`'s 0 and `dnf` would never run. With it, the pipeline
fails, and `||` tries `dnf`.

## Try it

On the lab (`outpost lab up`), from the workspace folder.

`set -e` stops, and what it ignores:

```
ssh -F lab/ssh_config lab-node-1 bash -s <<'EOF'
bash -c 'set -e; false; echo "not printed"'; echo "status $?"
bash -c 'set -e; false && true; echo "printed: false was in an && list"'
bash -c 'set -e; f() { false; echo "printed: set -e is off inside f"; }; f || true'
EOF
```

`set -u`, and the default that saves you:

```
ssh -F lab/ssh_config lab-node-1 'bash -c "set -u; echo \${NOPE:-empty}; echo \$NOPE"; echo "status $?"'
```

A pipeline's status, and SIGPIPE:

```
ssh -F lab/ssh_config lab-node-1 bash -s <<'EOF'
false | true; echo "plain: $?"
set -o pipefail; false | true; echo "pipefail: $?"
yes | head -1 >/dev/null; echo "PIPESTATUS: ${PIPESTATUS[*]}"
EOF
```

The last line prints `141 0`: `yes` died of SIGPIPE once `head` had its line.

The real thing. After `outpost infra setup dev`, run the verifications, then look at one of the
scripts Outpost left on the node:

```
outpost infra verify dev
ssh -F lab/ssh_config lab-node-1 cat /usr/local/sbin/outpost-hosts
ssh -F lab/ssh_config lab-node-1 '/usr/local/sbin/outpost-hosts; /usr/local/sbin/outpost-hosts; grep -c gitea.lab /etc/hosts'
```

The script ran twice and the name is still in `/etc/hosts` once: idempotent.

## What went wrong here

**A check that only looks for what must not be there passes on nothing.** This one is in
[design/decisions.md](../../design/decisions.md), and it is a shell lesson three times over. From
0.1.0, setup wrote the apt source only if `curl -fsI` (a HEAD request) found the suite in Gitea; Gitea
answers HEAD on those files with 405, so every apt node got an empty `outpost.list`. Nothing noticed.
"package sources are gitea only" looked for lines pointing elsewhere and found none, which passes on an
empty file. "package index updates offline" ran `apt-get update | tail -3`, which succeeds with no
sources and reports `tail`'s status anyway. The fixes are all visible in
[`verify.py`](../../outpost/infra/verify.py): every "only X" check got an "at least one X" half
(`gitea_count` in `gitea_only_sources_by_family`), and the index check takes the tool's own status.
Lessons from the record: "every 'only X' check needs an 'at least one X' half; and in a shell check, a
pipeline's status is its last command's."

**`!` and `pipefail` together.** The "none points elsewhere" half of the apt check was
`! grep -rhs '^deb ' /etc/apt/sources.list /etc/apt/sources.list.d/ | grep -v <gitea>`. Setup parks
`/etc/apt/sources.list`, so on every node it set up the first `grep` exits 2 (a missing file, even with
`-s`). Under `pipefail` the pipeline's status is then 2 whatever the second `grep` found, and `!` turns
any failure into success: a foreign `deb` line in `sources.list.d/` passed. Now
`no_line_other_than(lines, allowed)` in [`verify.py`](../../outpost/infra/verify.py) writes
`! { lines || true; } | grep -vF -- allowed`, so only the second `grep` decides, and
`run_sources_check` in [`tests/test_infra.py`](../../tests/test_infra.py) runs the checks under
`pipefail`, as `Host.run` does (it did not, which is how this got past the tests). Lesson: `!` in
front of a pipeline negates every way it can fail; make sure only one command can fail it
([design/changes/0008](../../design/changes/0008-verifications-and-report.md)).

**A flaky version check.** "coredns at pinned version" was once `coredns -version | grep -q 1.15.0`,
and failed now and then after a reboot. `coredns -version` writes two lines; `grep -q` exits after the
first; the second write dies of SIGPIPE; `pipefail` reports it. `output_contains` replaced it, and the
docstring of `test_a_version_verification_survives_a_tool_that_writes_after_the_match` in
[`tests/test_infra.py`](../../tests/test_infra.py) tells the story. Lesson: under `pipefail`, never
pipe a command that may write more into a reader that may stop early.

**`ID_LIKE: unbound variable`.** `case " $ID $ID_LIKE "` stopped under `set -u` on Debian and Alpine,
which have no `ID_LIKE`, so two verifications always failed there, and `outpost infra upgrade` stopped
before it ran anything. The same happened with `PRETTY_NAME` in the facts script of `outpost hosts`.
Three tests in [`tests/test_infra.py`](../../tests/test_infra.py) (`..._without_id_like_under_set_u`,
`..._without_pretty_name_under_set_u`) now run those scripts with real `os-release` texts, the way
`Host.run` does. Lesson: under `set -u`, every optional variable needs `${X:-}`.

**Quoting with the wrong language.** k3s's `args:` from `servers.yml` went into the install command
quoted with Python's `repr()`. That gives Python quotes, not shell quotes: an argument containing `'`
came out in double quotes, inside which the shell expands `$` and backquotes. `shlex.quote` fixed it,
and `test_k3s_args_reach_the_installer_exactly` checks that `$(touch ...)` in `args:` does not run.
The egress `--reason` bug in chapter [01](01-ssh.md) is the same mistake. And the workflow generator
of the demo uses plain `str.replace` because `${{ secrets.X }}` and Python's `.format()` do not mix
(also in decisions.md).

## Exercises

1. **Spot the swallowed failure.** The lab's image is built from
   [`templates/lab/Dockerfile`](../../outpost/templates/lab/Dockerfile). Its long `RUN` line is
   `apt-get update && apt-get install ... && ... && systemctl mask ... || true`. Which commands does
   that `|| true` cover? What happens to the image if `apt-get install` fails? Rewrite it so only
   `systemctl mask` may fail (hint: a `{ ...; }` group), and prove it still builds with
   `outpost lab up`.
2. **Both halves, and `!`.** "npm points at gitea" in [`verify.py`](../../outpost/infra/verify.py)
   once checked only that `/etc/npmrc` names Gitea; read `npm_registry_is_gitea_only` for both halves
   (and [design/changes/0008](../../design/changes/0008-verifications-and-report.md), section 3). Now
   look at "pip points at gitea": `! grep -rqs extra-index-url /etc/pip.conf /root/.pip /root/.config/pip`.
   `/root/.pip` is usually missing, so `grep` meets an error. Does this `!` have the problem that
   `no_line_other_than` fixes? Read what `man grep` says about `-q` and the exit status, then prove
   your answer with `bash -c 'set -o pipefail; ...'` and a temporary folder.
3. **A tab in `/etc/hosts`.** `boot_script` looks for `' gitea.lab$'`, a space then the name. Many
   `/etc/hosts` files separate with tabs. What does the script do on a file that already has
   `172.31.252.10<TAB>gitea.lab`? Change the pattern to `[[:space:]]name$`, and update the expected text
   in `test_compose_setup_configures_node_then_installs_docker_from_gitea` in
   [`tests/test_infra.py`](../../tests/test_infra.py). Bonus: the `.` in `gitea.lab` is a regex
   wildcard. Does it matter here?
4. **Why the inner group?** In `verification_script`, remove the inner `( ... )` around `{command}`
   and write a test in [`tests/test_infra.py`](../../tests/test_infra.py) that runs the script with
   `run_like_host_run` and two verifications: `echo 'the reason' >&2; false`, then `exit 0`. Which
   detail does `parse_verifications` give the first one, with and without the group? Does the
   `exit 0` stop the script in either case, and why not?
5. **SIGPIPE by hand.** Find another `| head` or `| grep -q` in a script under `outpost/` that runs
   under `pipefail` (`grep -rn "| head -1" outpost`). For each, decide whether the writer can write
   after the reader exits. Which are safe, and why?

## Further reading

- [Bash Reference Manual](https://www.gnu.org/software/bash/manual/bash.html), especially "The Set
  Builtin", "Pipelines", "Quoting" and "Redirections"; locally `man bash`
- [POSIX Shell Command Language](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html):
  what `sh` must do, everywhere
- [BashFAQ/105: Why doesn't set -e do what I expected?](https://mywiki.wooledge.org/BashFAQ/105)
- [Python `shlex.quote`](https://docs.python.org/3/library/shlex.html#shlex.quote)
- `man 7 signal`: SIGPIPE and the other signals
- [ShellCheck](https://www.shellcheck.net/): a linter that catches most of the traps above

**Next:** [03 · systemd: services and the boot](03-systemd.md)
