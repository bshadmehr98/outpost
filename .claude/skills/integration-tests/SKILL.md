---
name: integration-tests
description: Run Outpost's integration suite or a lab run to prove a change works on real servers - Docker, the lab containers, real Gitea and real mirrors. Use when a change touches what runs on servers, the registries, fetch or the lab, and before saying such a change is done.
---

# Integration tests

The unit suite proves the scripts Outpost sends; only real servers prove that they work. The lab
(`outpost/lab.py`) is Ubuntu containers with systemd and sshd on a private Docker network; the
integration suite drives it over ssh like real servers.

1. Needs Docker (with privileged containers) and the internet (fetch). The full suite takes about 30
   minutes; a VPN or a laptop resolver can make fetch flaky.
2. The parts:
   - `tests/integration/test_real_gitea.py`: the client and upload against a real Gitea in Docker;
   - `tests/integration/test_full_flow.py`: init, lab, fetch, gitea setup, upload, infra setup,
     verify, checks, the demo, a reboot test.
3. Run: `OUTPOST_INTEGRATION=1 .venv/bin/python -m pytest -q tests/integration -x` (one test:
   `... tests/integration/test_full_flow.py::<name> -x -vv`).
4. By hand, on the lab, in a scratch workspace outside the repository:
   `outpost init /tmp/ws && cd /tmp/ws && outpost lab up && outpost fetch && outpost gitea setup &&
   outpost upload && outpost infra setup dev && outpost infra verify dev`;
   `ssh -F lab/ssh_config lab-node-1` to look around; `outpost lab down` at the end. These commands
   change servers, so the permission settings ask first.
5. CI runs the suite on pushes to `main` and on demand (`gh workflow run tests`); a pull request that
   changes server code says in its body whether it was run, and the result.
6. Report what ran and what passed. When it could not run (no Docker, no internet), say so plainly.
