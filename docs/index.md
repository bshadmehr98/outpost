# Outpost documentation

Outpost runs Gitea, Docker, Swarm or k3s on servers that never touch the internet. You run it on
your laptop. The servers only need ssh.

```mermaid
flowchart LR
    L["Laptop<br/>outpost CLI or dashboard"]
    G["Gitea server<br/>packages, images, git, CI<br/>sealed"]
    N["Nodes<br/>Compose / Swarm / k3s<br/>sealed"]
    I(("Internet"))
    I -- "fetch (when you have it)" --> L
    L -- "ssh: install, upload, configure" --> G
    L -- "ssh: configure, seal, verify" --> N
    N -- "https: pip, npm, apt, images, git" --> G
```

The docs come in six sections. Read them in this order the first time; later, jump to the one you
need.

## Home and Quickstart

- This page: the map of the docs.
- [Quickstart](quickstart.md): the whole flow on one page. Use it the second time, once you know
  the steps.

## Guide

[The guide](guide/01-the-problem.md) has ten chapters, from the idea to a deployed app. You follow
it on a lab in Docker or on real servers. Each chapter says what a step does on each server.

## Architecture

The technical description of the whole tool: how it is built and why each piece is there.

- [Overview](architecture/overview.md): the pieces, the data flow, the trust boundaries.
- [Walkthrough](architecture/walkthrough.md): three commands followed through the code, file by file.
- [Code map](architecture/code-map.md): every module in one line, and where to start for a task.
- [The box](architecture/box.md), [Gitea](architecture/gitea.md), [what a node runs](architecture/nodes.md),
  [the seal](architecture/egress.md), [named exceptions](architecture/proxy.md),
  [CI on sealed nodes](architecture/ci.md), [what it proves](architecture/security.md).

## Reference and Glossary

Look things up here: [commands](reference/cli.md), [`servers.yml`](reference/servers.md),
[needs files](reference/needs.md), [Dockerfiles](reference/dockerfiles.md),
[checks](reference/checks.md), [the workspace and state files](reference/workspace.md),
[the dashboard](reference/dashboard.md), [day two](reference/maintenance.md),
[mirrors and releases](reference/distribution.md), [limits](reference/limits.md).

The [glossary](glossary.md) gives one word for each idea. The code, the docs and the dashboard use
those words.

## Learn

[The course](learn/README.md) teaches systems engineering from zero, with Outpost's code as the
example: ssh, shell scripts, systemd, networks, DNS, the firewall, TLS, package managers, container
images, orchestrators, CI, testing and security. Each chapter uses the real files, the real
mistakes made while building Outpost, and exercises to run on the lab.

## Development

- [Development](development/development.md): set up, the one gate (`scripts/check.sh`), the layout.
- [Testing](development/testing.md) and [code style](development/style.md).
- [CONTRIBUTING.md](../CONTRIBUTING.md): how to propose a change.
- [Design](../design/README.md): why Outpost looks like this, the decisions, and the change records.
