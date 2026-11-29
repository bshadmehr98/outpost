---
name: add-verification
description: Add a verification to `outpost infra verify` or `outpost proxy verify` - a read-only shell command that proves one fact about a node, with both halves of "only X", the right exit status and a stable name. Use when a new guarantee needs proving on real servers, or a bug got past verify.
---

# Add a verification

Verifications are `(name, command)` pairs in `outpost/infra/verify.py` (`node_verifications`, every
node), a type's `verifications(ctx)` (`compose.py`, `swarm.py`, `k3s.py`), `runner.verifications()`, and
`infra/proxy/verify.py`. They all run as one script (`verification_script`) and print
`CHECK|name|OK|detail` lines.

1. **The name is an API**: the report, the dashboard and the tests read it. Short, says the fact
   ("egress seal survives reboot"). Never rename one without updating every reader.
2. **Read only.** A verification never changes the server.
3. **Prove the server side**: `docker info` (the daemon), not `docker --version` (the client).
4. **Both halves**: "only Gitea" also proves "at least one Gitea source" (`gitea_only_sources_by_family`
   is the model): a check that only looks for what must not be there passes on nothing.
5. **Exit status**: the command's own (`out=$(tool); rc=$?; ...; test $rc -eq 0`), not a pipeline's last
   command; `output_contains(command, text)` instead of `command | grep -q` (SIGPIPE under `pipefail`).
6. **The distro**: `by_family(apt=..., apk=..., rpm=...)` when the command differs per family; `${X:-}`
   for any variable that may be unset (`set -u`).
7. **Detail**: the last line of output is shown on failure; make it say what is wrong and the fix.
8. **Tests**: `tests/test_infra.py` (it is in the script; a FakeHost answer for OK and for FAIL parses as
   such), and the integration suite proves it passes on a real node and fails when broken.
9. `sync-docs`: `docs/guide/08-prove.md` lists what verify proves; `design/current.md` §9.
