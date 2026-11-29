---
name: plan-change
description: Plan a design change to Outpost as a record in design/changes/ and get it approved before writing code. Use after start-task when a change touches the CLI, a config schema, the workspace layout, state files, what lands on servers, the seal, a guarantee, or adds a kind, infra type, distro family or dependency.
---

# Plan a design change

1. Read `design/current.md` (§1 goals and non-goals, the sections the change touches, §9 guarantees),
   `design/decisions.md` and the related records in `design/changes/`.
2. Next number: the highest `design/changes/NNNN-*.md` plus one.
3. Write `design/changes/NNNN-<short-name>.md` in the format of the existing records: Status `proposed`,
   Context, Problem, Options (at least two, one of them "leave it as it is"), Decision, Consequences,
   Migration and compatibility. Include:
   - the command line or `servers.yml` a user would write, as a sketch;
   - exactly what lands on each server (paths, units, scripts) and in `state/`;
   - the new or changed guarantees, numbered after the last `G-` in `design/current.md` §9;
   - the tests that will prove it: unit tests with `FakeHost`/`FakeGitea`, and integration tests.
4. Answer each risk the change touches, in the record:
   - **the seal**: can any traffic leave a node that could not before? Is it installed before what it
     protects? Does a reboot keep it? Does it hold for containers and pods, not only the host?
   - **idempotence**: what does a second run do? What does a run on a server set up by the previous
     version do (sealed servers in the field run the scripts an older Outpost wrote)?
   - **secrets**: is any token or password on a command line, in `state/`, a log or an error?
   - **air gap**: does a node need anything that is not in the box and Gitea?
   - **compatibility**: existing workspaces, `state/` files and servers keep working, or the record says
     how they migrate;
   - **a smaller option**: is there one that meets the need (`keep-it-simple`)?
5. Commit: `design: propose NNNN <short name>`.
6. **Stop and ask.** Give the user the decision and the open questions in a few lines, with the file
   path. Only the maintainer accepts a record. If the user is the maintainer and approves, set the status
   to `accepted (approved by the maintainer YYYY-MM-DD)`, commit, and continue with `implement-change`.
   Otherwise the status stays `proposed`; offer to open a pull request with the record alone (only when
   the user says so). On rejection set `rejected` with the reason and stop.
