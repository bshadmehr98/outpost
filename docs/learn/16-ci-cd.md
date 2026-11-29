# 16 · CI/CD with Gitea Actions

## What you will learn

- What a git server does, and what Gitea puts in one binary next to it
- What CI and CD mean, and the pieces every pipeline system has: workflows, jobs, steps, runners
- How Gitea Actions works: GitHub-compatible workflow files, `runs-on` labels, runners that call home
- Registering a runner: registration tokens, organisation level against instance level
- Host mode against docker mode, and why Outpost runs its runners in host mode
- Secrets, `${{ secrets.X }}`, and tokens with the smallest scopes that work
- Reading the demo's build-and-deploy pipeline line by line
- Why generating a workflow file with Python's `.format()` goes wrong

## Why Outpost needs it

An air-gapped system that can only be changed by hand is only half done. Teams push code and expect
it to be built, tested and deployed. Everything that does this on the internet (GitHub Actions, hosted
runners, the Actions marketplace) is out of reach. Gitea, already the one server everything depends on,
has a CI system built in. Outpost installs its runner on the nodes, so a `git push` builds and deploys
without anything leaving the sealed network. `outpost demo push` proves it with a real project.

## The idea

### Git servers, and what Gitea bundles

Git itself needs no server: any two clones can exchange commits. A **git server** is a place everyone
agrees to push to. It stores bare repositories and speaks git's protocols over HTTPS and ssh. Around
that, products add users and permissions, a web view, pull requests, issues, and an HTTP API.

Gitea is one such product, written in Go and shipped as one binary. Besides git hosting (HTTPS, and its
own ssh server, on port 2222 in Outpost's `app.ini`), the same process serves package registries (the
reason Outpost chose it, see [chapter 13](13-container-images.md)) and **Gitea Actions**, its CI. One
binary, one SQLite database, one data folder: one thing to install, back up and seal.

### CI and CD

**Continuous integration** (CI): every change pushed is built and tested automatically, so a broken
change is found minutes after it is made. **Continuous delivery or deployment** (CD): a change that
passed is also released, up to running it on the servers.

Every CI system has the same parts:

- a **trigger**: an event, such as a push to `main`;
- a **workflow**: a file in the repository that says what to do on that event;
- **jobs** in the workflow, which may depend on each other (deploy only after build);
- **steps** in a job, run in order; the job fails at the first step that fails;
- **runners**: the machines that execute jobs. The server only schedules and records.

```mermaid
sequenceDiagram
    participant Dev as you
    participant G as git server (Gitea)
    participant R as runner
    Dev->>G: git push
    G->>G: read .gitea/workflows/*.yml, queue the jobs
    R->>G: any job for my labels? (polls)
    G-->>R: job "build"
    R->>R: run the steps
    R->>G: logs, result
```

Note the direction of the arrows: the runner connects to the server, never the reverse. A runner on a
sealed node needs to reach only Gitea, which the seal allows.

### Gitea Actions

Gitea Actions reads workflows from `.gitea/workflows/` (or from `.github/workflows/` when there is no
`.gitea/workflows/`), in the same syntax as GitHub Actions. A minimal one:

```yaml
name: test
on:
  push:
    branches: [main]
jobs:
  unit:
    runs-on: dev
    steps:
      - run: python -m pytest -q
```

- `on:` is the trigger.
- `jobs:` maps a job id to the job. `needs: <id>` makes one job wait for another to succeed. Jobs
  without `needs` may run at the same time.
- `runs-on:` names a **label**. A runner announces labels when it registers, and a job goes only to a
  runner that has its label.
- A step is either `run:` (a shell script) or `uses:` (an **action**, a reusable step published as a
  git repository, such as `actions/checkout`). Actions must be downloaded when the job runs.
- `${{ ... }}` is an **expression**, evaluated by the CI system before the shell sees the line.
  Contexts give values: `gitea.sha` (the commit), `gitea.repository`, `gitea.server_url`, and
  `secrets.NAME`. Gitea also accepts `github.` for compatibility.

### Runners: registration, levels and modes

A runner has to be **registered** before Gitea gives it jobs. Gitea issues a **registration token**;
`register` exchanges it for the runner's own credentials, stored in a `.runner` file, and announces the
runner's name and labels. From then on the runner's `daemon` polls Gitea for work.

Where you get the registration token decides who may use the runner:

- **instance level** (site administration): every repository on the server. Getting the token needs an
  admin.
- **organisation level**: every repository in one organisation. Needs an owner of the organisation,
  with a token that has the `write:organization` scope.
- **repository level**: one repository.

A label also carries a **mode**, in the form `name:mode`:

- `name:docker://<image>`: each job runs in a fresh container of that image. Clean and isolated, but the
  image must be pulled, and actions such as `actions/checkout` must be fetched from somewhere.
- `name:host`: each job runs as plain shell commands directly on the runner's machine, as the runner's
  user. No image, no isolation from the machine.

### Secrets and tokens

A job often needs a credential: a password for a registry, a key for a server. You do not put it in the
workflow, which is in git for everyone to read. You store it in Gitea as a **secret** on the repository
or organisation, and the workflow says `${{ secrets.NAME }}`. Gitea puts the value in when the job runs
and hides it in the job log.

Gitea also gives every job an **automatic token**, `GITEA_TOKEN`, valid only while the job runs and only
for its own repository. It is enough to fetch the source.

Gitea's API tokens have **scopes**: `read:repository`, `write:package`, `write:organization`,
`write:admin` and so on. A token can do only what its scopes allow. **Least privilege** means giving each
token the fewest scopes that do its job, so that a stolen token does the least harm.

## Where it is in the code

### Actions switched on

[`gitea/setup/files.py`](../../outpost/gitea/setup/files.py) writes Gitea's `app.ini` with:

```ini
[actions]
ENABLED = true
```

and `OFFLINE_MODE = true` under `[server]`, so Gitea itself never tries to reach the internet.

### The runner on the first node

[`infra/runner.py`](../../outpost/infra/runner.py) installs the runner on the first node of each
infrastructure, as the last step of `outpost infra setup`. Its labels:

```python
def labels_for(servers: Servers, alias: str) -> list[str]:
    """The labels a runner on `alias` offers: one per infrastructure whose first node it is,
    plus `docker` when any of those infrastructures gives it Docker."""
    mine = [i for i in servers.infrastructures.values() if i.nodes[0] == alias]
    labels = [f"{i.name}:host" for i in mine]
    if any(i.type in ("compose", "swarm") for i in mine):
        labels.append("docker:host")
    return labels
```

In the lab, `lab-node-1` leads `dev` and `prod`, so its runner has `dev:host`, `prod:host` and
`docker:host`; `lab-k3s` has `k8s:host`. `runs-on: dev` means "on the dev node". Every label is `:host`.

The registration token comes from the organisation, in
[`gitea/client.py`](../../outpost/gitea/client.py):

```python
    def runner_registration_token(self, org: str | None = None) -> str:
        """A token that registers a runner for the organisation, so every repository in it can use the
        nodes. Organisation level needs only write:organization, where the instance level needs admin."""
```

`install()` registers once. It registers again only when Gitea does not know the runner's name (a
reinstalled Gitea) or the `.runner` file is missing. And it keeps the token off the command line:

```python
    return (
        f"systemctl stop outpost-runner 2>/dev/null || true\nrm -f {REGISTRATION}\ncd {RUNNER_HOME}\n"
        f"HOME={RUNNER_HOME} GITEA_RUNNER_REGISTRATION_TOKEN={shlex.quote(registration_token)} "
        f"{BIN} register --config {CONFIG} --no-interactive --instance {gitea_url} "
        f"--name {shlex.quote(name)} --labels {shlex.quote(','.join(labels))}"
    )
```

Any user can read any process's command line with `ps`. A process's environment can be read only by
its own user and by root. `Host.run`
sends the script on stdin (chapter [01](01-ssh.md)), so the token is on no command line anywhere.
`test_runner_labels_and_install` in [`tests/test_demo.py`](../../tests/test_demo.py) asserts
`not host.ran("--token")`.

The runner's configuration, `RUNNER_CONFIG`, sets `capacity: 1` (one job at a time per node),
`timeout: 1h`, no cache server, and `workdir_parent: /var/lib/outpost-runner/work`. The unit
`outpost-runner.service` runs `gitea-runner daemon` with the labels on its command line, ordered
`After=network-online.target outpost-egress.service docker.service k3s.service`.

### Why host mode

The module docstring says it: "jobs run as shell steps directly on the node, which already has Docker
(or k3s) and already can reach nothing but Gitea. No job containers, no images to mirror, no actions to
vendor." Docker mode would need a job image in Gitea, `actions/checkout` and its dependencies copied in,
and Docker inside the job container for builds. Host mode needs none of that, and a job is under the
same seal as everything else on the node, so a workflow cannot be a way around it.

The price is written down in [limits](../reference/limits.md): the unit has no `User=`, so **jobs run
as root** on the first node. Whoever can push a workflow into the organisation has root on those nodes.
A separate user would not change much, because the deploy steps need `docker` and `k3s kubectl`, both
root in all but name. So write access to the organisation's repositories should go only to people you
would give root on the nodes.

### The demo's pipeline

[`demo/workflow.py`](../../outpost/demo/workflow.py) writes `.gitea/workflows/deploy.yml` from
`servers.yml`: one `build` job, and one deploy job per infrastructure that is set up. For the lab,
`outpost demo push` generates (abridged):

```yaml
name: deploy
on:
  push:
    branches: [main]
env:
  GITEA: gitea.lab
  ORG: pkgs
  IMAGE: gitea.lab/pkgs/demo

jobs:
  build:
    name: build the image on a sealed node
    runs-on: docker
    steps:
      - name: Get the source from Gitea
        run: |
          curl -fsSL -H "Authorization: token ${{ secrets.GITEA_TOKEN }}" \
            "${{ gitea.server_url }}/api/v1/repos/${{ gitea.repository }}/archive/${{ gitea.sha }}.tar.gz" | tar -xz --strip-components=1
      - name: Build (apt and pip are answered by Gitea; the Dockerfile fails if the internet is reachable)
        run: docker build --build-arg GITEA=$GITEA --build-arg ORG=$ORG --build-arg GIT_SHA=${{ gitea.sha }} -t $IMAGE:${{ gitea.sha }} .
      - name: Push the image into Gitea's registry
        run: |
          echo "${{ secrets.PACKAGE_TOKEN }}" | docker login $GITEA -u outpost --password-stdin
          docker push $IMAGE:${{ gitea.sha }}

  dev:
    name: deploy to dev (compose)
    needs: build
    runs-on: dev
    steps:
      - name: Get the source from Gitea
        ...
      - name: docker compose up (the node pulls the image from Gitea)
        run: IMAGE=$IMAGE:${{ gitea.sha }} INFRA=dev PORT=8000 NODE=$(hostname) docker compose -p demo-dev -f compose.yml up -d --pull always --remove-orphans
      - name: It answers on port 8000 with this commit
        ...
```

Read it in order:

- **No `uses:`.** There is no `actions/checkout`, because an action would have to be fetched from
  somewhere and the only somewhere is Gitea. The source comes as a tarball from Gitea's archive API,
  with the job's automatic token.
- **Build on a sealed node.** The image is tagged with the commit, `$IMAGE:${{ gitea.sha }}`. The
  Dockerfile's last `RUN` fails the build if the internet answers (guide chapter
  [9](../guide/09-deploy.md)).
- **Push with a second token.** `PACKAGE_TOKEN`, not the automatic one. "What went wrong here" says why.
- **Deploy, then prove it.** Each deploy job ends by polling `http://127.0.0.1:<port>/healthz` until the
  answer carries this commit's sha. A green job means the new version serves, not just that a command
  exited 0. `prod` runs `docker stack deploy` and `k8s` runs `k3s kubectl apply` and
  `rollout status` (chapter [15](15-orchestrators.md)). On the lab, `dev` and `prod` both go to
  `lab-node-1`'s runner, so with `capacity: 1` they run one after the other.

### Secrets and the package token

[`demo/push.py`](../../outpost/demo/push.py) stores the secret on the repository on every push:

```python
        client.set_secret(endpoint.org, NAME, "PACKAGE_TOKEN", package_token(system, client))
```

`package_token()` makes the token once, with `PACKAGE_TOKEN_SCOPES = ["write:package", "read:repository"]`,
keeps it in `secrets/gitea-package-token`, and makes a new one when Gitea no longer lists a token ending
in the same eight characters (the lab was recreated). Gitea creates and lists tokens only against the
user's password, so this is the one place that uses `secrets/gitea-admin-password`.

The token Outpost itself keeps is narrow too. From `files.py`:

```python
TOKEN_SCOPES = "write:organization,write:repository,write:package,read:user,read:misc"
```

No `write:admin`, no `write:user`: "a stolen secrets/gitea-token cannot take over the server". This is
also why runners are registered on the organisation: the instance-level token would need admin.

### Committing without git

`demo push` needs no git on the laptop. `_commit_changes` lists the repository's files with their git
blob shas, computes the same sha for each local file (`git_blob_sha`: sha1 of `blob <size>\0` plus the
content), and sends only what differs, in one commit, through Gitea's contents API. A second push with no
edits commits nothing and starts no workflow. Your own projects use plain `git push` (guide chapter 9).

## Try it

With the lab up and the infrastructures set up ([guide chapter 7](../guide/07-nodes.md)):

```
outpost demo push
cat demo/.gitea/workflows/deploy.yml
outpost demo status
```

Open `https://172.31.252.10/pkgs/demo/actions` in a browser (accept the CA warning, or trust
`pki/ca.crt`) and watch the jobs. The organisation's settings in Gitea list the runners under Actions.

On a runner node:

```
ssh -F lab/ssh_config lab-node-1
systemctl cat outpost-runner          # the labels on the command line
cat /etc/outpost/runner.yaml
journalctl -u outpost-runner -n 30    # it picks up jobs
ls /var/lib/outpost-runner/work
docker ps                             # what the deploy jobs started
exit
```

Then break it on purpose, as guide chapter 9 suggests: add a package to `demo/requirements.txt` without
fetching it, run `outpost demo push`, and watch the build fail within a second with pip naming Gitea's
index. Put it back and push again.

## What went wrong here

**Gitea's automatic job token cannot push packages.** The first workflow ran `docker login` with
`GITEA_TOKEN`, and it failed with "unauthorized". The job token can read the repository, not write to the
container registry. A token with `write:package` has to be created with the password and stored as a
repository secret, which is what `package_token()` and `PACKAGE_TOKEN` are.

**Tokens outlive servers.** Recreating the lab, or reinstalling Gitea, left a stored token that the new
server did not know, and every API call failed with 401. Now each stored token is checked on use and
replaced when Gitea does not know it, the package token by its last eight characters. Lesson: anything
stored about a server should be verifiable against the server.

**`.format()` and workflow files do not mix.** The deploy steps are templates with the infrastructure's
name and port in them, and they also contain `${{ gitea.sha }}`. With `str.format`, `{{` means a literal
`{`, so the template must double every brace, and a missed one is worse than an error:

```python
>>> "IMAGE=$IMAGE:${{ gitea.sha }} PORT={port}".format(port=8000)
'IMAGE=$IMAGE:${ gitea.sha } PORT=8000'
>>> "echo ${ secrets.X } {port}".format(port=1)
KeyError: ' secrets'
```

The first raises no error, but the step no longer holds an expression: Gitea leaves
`${ gitea.sha }` alone and the shell gets it. So `_fill()` uses `str.replace` on two named placeholders:

```python
def _fill(template: str, name: str, port: int) -> str:
    """A step template with the infrastructure's name and port in it."""
    return template.replace("{name}", name).replace("{port}", str(port)).rstrip("\n")
```

The one f-string left in `workflow()`, the push step, shows what the other way costs:
`${{{{ secrets.PACKAGE_TOKEN }}}}` to get `${{ secrets.PACKAGE_TOKEN }}`.

**A token with `--scopes all` is a root password.** The first version kept an all-scope admin token in
`secrets/gitea-token`. It could create users and change the admin password. Now it has the five scopes
above, the runners belong to the organisation, and the integration suite checks that the token gets a 403
from the admin API.

## Exercises

1. Add a `lint` job to the generated workflow, on the `docker` label, and make `build` wait for it
   (`needs: lint`). One `run:` step is enough. If the step needs a value from Python, use a placeholder
   and `str.replace`, not `.format()`. Extend
   `test_workflow_is_valid_yaml_with_one_deploy_job_per_infrastructure` in `tests/test_demo.py` to check
   the job order and that `${{ gitea.sha }}` survived.
2. Rewrite the push step in `workflow()` without the f-string (no `{{{{`), with a placeholder for the user.
   The same test in `tests/test_demo.py` must still pass.
3. `register_script()` puts the registration token in an environment variable rather than `--token`.
   Explain on paper who on the node could still read it, and when. Then check what
   `test_runner_labels_and_install` in `tests/test_demo.py` asserts about it.
4. On the lab, look up the runner in Gitea's organisation settings, then delete
   `/var/lib/outpost-runner/.runner` on `lab-node-1` and run `outpost infra setup dev`. What does the
   log say, and why (read `install()`)?
5. The demo's job token, `GITEA_TOKEN`, and `PACKAGE_TOKEN` are both available to every job. Which jobs
   need which? Sketch how you would keep `PACKAGE_TOKEN` out of the deploy jobs. GitHub has
   *environments* for this; does your Gitea version? (See the comparison page in Further reading.)

## Further reading

- [Gitea Actions overview](https://docs.gitea.com/usage/actions/overview),
  [quick start](https://docs.gitea.com/usage/actions/quickstart),
  [the runner](https://docs.gitea.com/usage/actions/act-runner) (labels and modes),
  [compared with GitHub Actions](https://docs.gitea.com/usage/actions/comparison)
- [Gitea secrets](https://docs.gitea.com/usage/secrets)
- [Gitea API usage](https://docs.gitea.com/development/api-usage) (tokens and scopes)
- [GitHub Actions workflow syntax](https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions),
  which Gitea follows
- [Python's format string syntax](https://docs.python.org/3/library/string.html#formatstrings)
- In this project: [CI on sealed nodes](../architecture/ci.md), [Gitea](../architecture/gitea.md),
  [limits](../reference/limits.md), [guide chapter 9](../guide/09-deploy.md)

**Next:** [17 · Python for systems tools](17-python-for-systems-tools.md)
