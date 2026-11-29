---
name: debug-failure
description: Find the cause of an Outpost bug, a failing test or a broken setup before changing code - reproduce, read the evidence on the laptop and the server, test one hypothesis at a time, fix the cause, keep a regression test. Use for any bug report, test failure or unexpected behaviour.
---

# Debug a failure

1. **Reproduce** with the smallest command: one test
   (`.venv/bin/python -m pytest <path>::<test> -x -vv`), one `outpost` command on the lab
   (`outpost lab up`, then the step), or a short script.
2. **Read the evidence before guessing:**
   - the full error. Outpost's errors name the server: `[lab-node-1] ...`. `Unreachable` means ssh never
     ran the command; `CommandFailed` carries the command's own output;
   - `outpost --dir <ws> <command>` with logging at DEBUG (`python -c 'import logging;
     logging.basicConfig(level=logging.DEBUG); from outpost.cli import main; main([...])'`): every ssh,
     scp, HTTP and openssl call with its exit code and duration;
   - the workspace: `state/*.json`, `state/hosts/<alias>.json`, `state/runs/*.log` (dashboard runs);
   - on the server: `journalctl -u <unit>`, `/var/log/outpost-egress.log`, `iptables -S OUTPOST`,
     `iptables -t security -S OUTPOST`, `outpost-egress status`, the client files in `/etc/outpost/`;
     a forbidden connection fails at once with "administratively prohibited": the host it names is
     what the box is missing;
   - `outpost/ui/explain.py`: the known failures and their fixes;
   - `git log -p` of the code involved, and `design/decisions.md` "What we learned".
3. **Write a failing test** that reproduces it before fixing (`FakeHost` for a server step).
4. **One hypothesis at a time.** Say what you expect to see if it's true, check it, change one thing.
5. **Fix the cause**, not the symptom. Never loosen a test or a verification, never catch and ignore an
   error, never add a retry to hide it, never open the seal to make something pass.
6. If the cause is a design gap, note it in `design/decisions.md` or start `plan-change`. If it taught a
   lesson, add it to "What we learned" (`sync-docs`).
7. Commit as `area: fix ...` with the cause and the fix in the body.
