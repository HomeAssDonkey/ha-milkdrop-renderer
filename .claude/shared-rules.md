# Shared rules for the owner's repos

This file is synced into every one of the owner's repos from `HomeAssDonkey/claude-repo-template` (`shared/.claude/`). Don't edit it here: change it there, and the sync updates every repo.

## Pull requests

These are the same in every one of the owner's repos; change them in all of them or none.

- Work goes on a `claude/<short-topic>` branch made from `main`, in small commits with plain messages. Never push to `main`, force-push, delete a branch or merge; the owner reviews and merges. (A hook, `.claude/hooks/guard-push`, blocks such pushes; don't look for a way around it.)
- The one exception: the rules-sync workflow in `claude-repo-template` commits the synced `.claude/` files straight to each repo's `main`. Claude itself never pushes to `main`.
- Every pull request aims at `main`, never at another branch (a PR merged into a branch that is already in `main` never reaches `main`). If it needs another PR merged first, say which.
- Draft means Claude is actively working on the PR right now. When Claude's turn ends and it is back to the owner, the PR must be out of draft, open and able to be merged (no conflicts with `main`, no failing checks that the PR caused). Before ending a turn, check every PR touched in it and mark it ready. The owner merges only ready PRs.
- Waiting on the owner is not a reason to stay in draft: not for a test on the real device, a review, an answer or another PR. Mark it ready and put what is still untested or undecided at the top of the description, and in the reply to the owner. Only leave a PR in draft at the end of a turn if merging it as it stands would break something or the owner asked for that, and then say so and why in the reply.
- The PR description says what changed and why, how to test it, and anything risky (wiring, mains power, flashing a device, Home Assistant changes).
- Before changing a ready PR, put it back to draft and say why in a PR comment; mark it ready again before the turn ends. Before pushing to a PR's branch, check it is still open (`gh pr view <n> --json state`); once it is merged, changes go in a new PR from `main`. Never edit a merged PR's description to cover unmerged work.
- To switch: `gh pr ready <n>` (ready) and `gh pr ready <n> --undo` (draft). Cloud sessions block those; there use `gh api -X POST repos/<owner>/<repo>/pulls/<n>/ccr/ready_for_review` and `.../ccr/convert_to_draft`. Then check that it took: `gh api repos/<owner>/<repo>/pulls/<n> --jq .draft`.
- Every pull request includes a changelog entry in this repo's changelog (`CHANGELOG.md`, unless the project rules in `CLAUDE.md` name another path): newest first, in plain language, saying what changed and what to do after merging. If there is none yet, the PR starts one.
- Home Assistant shows an app's (add-on's) changelog only if it can find it, so in a repo with an app:
  - `CHANGELOG.md` sits in the app's own folder, next to its `config.yaml`, not at the top of the repo.
  - A change to the app bumps `version` in `config.yaml` and goes under a heading that is exactly that version (`## 1.2.3`: no `v`, no date), newest first. Home Assistant shows everything from the new version's heading down to the installed one's.
  - `## Unreleased` at the top is only for changes that don't touch the app (docs, rules, tests).
  - If the build makes the version, the repo's `CLAUDE.md` says how its changelog works. A HACS integration shows its GitHub release notes instead, so each version needs a release.
- Home Assistant and ESPHome changes are delivered as files in the PR for the owner to apply. Never write to Home Assistant directly (reading its state is fine); the HA connectors are read-only on purpose, so don't look for a way around that. Give any HA-side setup as steps for the owner. Install anything on Home Assistant only through the Apps store or HACS, with the owner's approval, never through the Supervisor API.

## New repos

- Create every new GitHub repo from the template: `gh repo create HomeAssDonkey/<name> --private --template HomeAssDonkey/claude-repo-template` (or **Use this template** on GitHub). Where a tool can't use a template, create the repo and copy the template's files in on a branch with a PR.
- Ask the owner first whether it should be private or public. A public repo ships no push-permission rules: follow the template README's steps for public repos.
- Then add the repo to `repos.txt` in `claude-repo-template` (in a PR), so the rules sync reaches it, and tell the owner to add the new repo to the `RULES_SYNC_TOKEN` token's repository list.

## Line endings

- Scripts and config files use Linux (LF) line endings, even when edited on Windows: a shell script saved with Windows line endings fails on Linux and in Git Bash. `.claude/.gitattributes` enforces this for the synced files; a repo with scripts should have `*.sh text eol=lf` (or similar) in its own `.gitattributes`.
- Don't change the line endings of files a task doesn't touch: re-saving a whole repo makes a huge diff that hides the real change.
