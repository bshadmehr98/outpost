# Security

Outpost's job is to keep servers from reaching the internet, and it holds the keys of the system it
builds. A flaw in either is a security issue.

## Report privately

Use [GitHub's private advisory form](https://github.com/bshadmehr98/outpost/security/advisories/new). Do
not open a public issue. Say what you found, how to reproduce it (the lab, `outpost lab up`, is a good
place), and what an attacker gains. Never send real `secrets/` or backups.

You will get an answer within a week. Fixes are released as soon as they are ready, and the advisory
credits you unless you ask otherwise.

## In scope

- traffic that leaves a sealed server, a container or a pod, other than what `design/current.md` §8
  allows, including after a reboot or a runtime restart;
- a secret (a token, a password, a private key) that reaches a command line, a log, `state/`, the report
  or a server it should not;
- the dashboard doing something for a page that is not its own (it listens on 127.0.0.1 only and checks
  `Origin`, `Content-Type` and `Host`);
- a box that passes `upload`'s checks after it was altered;
- a script Outpost sends that a value from `servers.yml` or a needs file can turn into other commands.

## Known limits

These are documented, not vulnerabilities: root on a server can open the seal (and the egress log shows
it); the seal does not filter inbound traffic; Actions jobs run as root on the runner node; the Docker
static tgz is the one pinned download without a sha256 pin (Docker publishes none for 29.9.2); Python
lockfile hashes are not checked; the swarm join token is on `docker swarm join`'s command line on the
worker while it joins. See
[docs/reference/limits.md](docs/reference/limits.md) and
[docs/architecture/security.md](docs/architecture/security.md).
