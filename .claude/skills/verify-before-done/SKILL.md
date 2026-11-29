---
name: verify-before-done
description: Prove Outpost work is done with command output before saying so - scripts/check.sh green, integration tests run or explained, everything committed, docs synced. Use before telling the user something is finished, fixed or passing, and before open-pr.
---

# Verify before saying "done"

Evidence first, claims after. "Should work" is not a result.

1. `scripts/check.sh`. It must exit 0. On failure fix the cause, never weaken a test, and run it again.
2. If the change touches what runs on servers (`egress.py`, `hostsfile.py`, `client_config/`, `infra/`,
   `gitea/`, `fetch/`, `oci/`, `lab.py`), run `integration-tests`, or say plainly that they were not run
   and why.
3. `git status` shows nothing uncommitted.
4. The `sync-docs` table has no unmet row.
5. Report with the evidence: the command and the lines that show the result (tests passed, checks
   passed). Say what was not verified.
