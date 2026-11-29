---
name: write-lesson
description: Write or update a chapter of Outpost's course in docs/learn/ - a systems subject (Linux, networks, trust, packaging, containers, testing, security) taught from zero with Outpost's real code as the example. Use when adding a chapter, when code a chapter quotes changes, or when a new lesson was learned the hard way.
---

# Write a lesson

The course index and the chapter template are in `docs/learn/README.md`. A chapter teaches the
**subject** properly, then shows where and why Outpost uses it. A reader should finish it able to use
the subject elsewhere, not only in Outpost.

1. **Sections, in order**: What you will learn / Why Outpost needs it / The idea (the teaching, from
   zero, small examples, a mermaid diagram where a picture helps) / Where it is in the code (linked files,
   excerpts copied exactly from the code) / Try it (commands on the lab that really work) / What went
   wrong here (from `design/decisions.md` "What we learned", accurately) / Exercises (3 to 6, real; a
   code exercise names the test file that proves it) / Further reading (man pages, RFCs, specs; real
   URLs).
2. **Accuracy first.** Every claim about Outpost is checked against the code now; every general claim is
   right (say where it varies by distribution or version). Commands and flags come from
   `.venv/bin/outpost <command> --help`, not memory.
3. **Plain English**, short sentences, the glossary's words. Define a term the first time it appears.
4. **Links**: relative (`../../outpost/egress.py`, `08-firewall.md`, `../guide/03-lab.md`); add the
   chapter to the table in `docs/learn/README.md` and to the Learn section of `mkdocs.yml`.
5. **Keep it current**: when code a chapter quotes changes, the excerpt changes in the same pull request
   (`sync-docs`). `grep -rn "<function or file>" docs/learn` finds the chapters.
6. `.venv/bin/python -m pytest -q tests/test_docs.py`; the `docs-reviewer` agent reviews the same list.
