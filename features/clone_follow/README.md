# clone_follow

Keeps an **authoring clone's** `main` in step with the shared remote, so a machine where people write notes does not fall behind the **service host** that commits to `main` on its own.

It fetches one branch and **fast-forwards the local ref only**. It never touches the working tree, the checked-out branch, or files an editor has open. The day branch takes `main` in at the instance's own merge point (in Marlin, day close).

Origin: the reference instance's marlin-adr-078 (git is the source of truth; services run on one host, authoring happens elsewhere) left "who makes the authoring clone pull?" unanswered. Operator choice, 2026-12-03: a timer that moves the `main` ref only.

## Behaviour

| Situation | Result | Exit |
|---|---|---|
| Remote has new commits, branch not checked out | `updated`: ref fast-forwarded (compare-and-swap) | 0 |
| Nothing new | `current` | 0 |
| Local has unpushed commits, remote has none new | `ahead`: left alone | 0 |
| Branch is checked out in any worktree | `skipped`: moving it would desync that tree; reports how many commits wait | 0 |
| Both sides have commits | `diverged`: nothing changed; a person reconciles | **1** |
| Bad input, not a repo, fetch failed or timed out | reported on stderr | **2** |

Exit 1 is deliberate: the unit shows **failed** so the divergence is loud. It is never merged silently.

## Safety

- Never prompts: `GIT_TERMINAL_PROMPT=0` and ssh `BatchMode`. The remote must authenticate without a person (for example HTTPS with a stored credential helper). A remote that needs a passphrase fails with exit 2 instead of hanging.
- Arguments go to git as a list, never through a shell. The branch name is checked with `git check-ref-format` before use.
- The fetch has a 60 s timeout.

## Install (systemd user units)

Copy `systemd/clone-follow.{service,timer}` to `~/.config/systemd/user/`, fill in `<lmf>` and `<clone>`, then:

```bash
systemctl --user daemon-reload
systemctl --user enable --now clone-follow.timer
journalctl --user -u clone-follow.service -n 20
```

Run by hand: `python3 -I clone_follow.py --clone <path> [--remote origin] [--branch main]`.

## Tests

`python3 -m pytest features/clone_follow` runs ten integration tests against real git repositories (a bare remote, a service-host clone, an authoring clone on a day branch).
