---
name: keep-it-simple
description: Write or reshape Outpost code so a newcomer can read it - one idea per file, top-down order, names that say what, small named steps instead of comments, the standard library, files as state. Use while writing any code in outpost/ or tests/, when ruff's complexity rule fails, and before handing work to the reviewers.
---

# Keep it simple

The rules are in `docs/development/style.md` and AGENTS.md; `outpost/ssh/` is the model to copy. This is
how to meet them well.

**Before writing**
1. Find where it belongs: the layer (AGENTS.md "Layout") and the package. The "where to start" list in
   `docs/architecture/code-map.md` names the touch points of the usual extensions; the `add-*` skills
   walk through them. If the change fits none, it may be a design change (`plan-change`).
2. Name the module after its one idea, in the glossary's words. If you can't name it in a few words, it
   is two modules, or a package with an `__init__.py` map.
3. Data first: the dataclass, the `state/` file or the file on the server; then the functions.

**While writing**
- Public first, helpers below their callers, grouped under `# -- section ----` lines.
- A function does what its name says. A yes/no function reads like a question (`token_works`). A function
  that builds shell says what the shell does (`print_owner_and_permissions`).
- A block that needs a comment to say *what* it does becomes a named variable or function
  (`save_stdin_to_file = all_of([...])`). Comments say *why*, what a shell flag does, or a known flaw.
- Shell for servers: one constant or small function per script, commented flag by flag where it is not
  obvious; `shlex.quote` every value; check-then-act so it is safe to run twice.
- Pass the `AirGappedSystem` to code that needs the whole system; pass plain values (`host`, `ctx`,
  `box: Path`) to code below it, so it stays easy to test.
- No new dependency, no thread, no `async`, no database, no daemon on a server. State is a JSON file in
  `state/`.
- No alias for an old name, ever.

**When a check fails**
- `C901` too complex: split the function into named steps that each mean something (`setup()` in
  `gitea/setup/__init__.py` is the shape). Never `# noqa` it without a comment that says why.
- A module with two ideas: make it a package (`ssh.py` became `outpost/ssh/`).

**Before handing over**
- Read the diff as a newcomer: can each new function be understood without opening another file? Is there
  a shorter, plainer version? Is anything unused?
- `scripts/check.sh`; the `simplicity-reviewer` agent reviews the same list.
