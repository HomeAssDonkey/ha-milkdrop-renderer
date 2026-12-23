# Shared rules for Adam's repos

This file is synced into every one of Adam's repos from `HomeAssDonkey/claude-repo-template` (`shared/.claude/`). Don't edit it here: change it there, and the sync updates every repo.

## Pull requests

These are the same in every one of Adam's repos; change them in all of them or none.

- Work goes on a `claude/<short-topic>` branch made from `main`, in small commits with plain messages. Never push to `main`, force-push, delete a branch or merge; Adam reviews and merges. (A hook, `.claude/hooks/guard-push`, blocks such pushes; don't look for a way around it.)
- The one exception: the rules-sync workflow in `claude-repo-template` commits the synced `.claude/` files straight to each repo's `main`. Claude itself never pushes to `main`.
- Every pull request aims at `main`, never at another branch (a PR merged into a branch that is already in `main` never reaches `main`). If it needs another PR merged first, say which.
- Open a PR as a draft, and mark it ready only once it is done and tested (on the real device where it can be). Adam merges only ready PRs. The description says what changed and why, how to test it, and anything risky (wiring, mains power, flashing a device, Home Assistant changes).
- Before changing a ready PR, put it back to draft (`gh pr ready --undo`) and say why in a PR comment; mark it ready again when done. Before pushing to a PR's branch, check it is still open (`gh pr view <n> --json state`); once it is merged, changes go in a new PR from `main`. Never edit a merged PR's description to cover unmerged work.
- Every pull request includes a changelog entry in this repo's changelog (`CHANGELOG.md`, unless the project rules in `CLAUDE.md` name another path): newest first, in plain language, saying what changed and what to do after merging. If there is none yet, the PR starts one.
- Home Assistant and ESPHome changes are delivered as files in the PR for Adam to apply. Never write to Home Assistant directly (reading its state is fine); the HA connectors are read-only on purpose, so don't look for a way around that. Give any HA-side setup as steps for Adam. Install anything on Home Assistant only through the Apps store or HACS, with Adam's approval, never through the Supervisor API.

## New repos

- Create every new GitHub repo from the template: `gh repo create HomeAssDonkey/<name> --private --template HomeAssDonkey/claude-repo-template` (or **Use this template** on GitHub). Where a tool can't use a template, create the repo and copy the template's files in on a branch with a PR.
- Ask Adam first whether it should be private or public. A public repo ships no push-permission rules: follow the template README's steps for public repos.
- Then add the repo to `repos.txt` in `claude-repo-template` (in a PR), so the rules sync reaches it, and tell Adam to add the new repo to the `RULES_SYNC_TOKEN` token's repository list.

## Line endings

- Scripts and config files use Linux (LF) line endings, even when edited on Windows: a shell script saved with Windows line endings fails on Linux and in Git Bash. `.claude/.gitattributes` enforces this for the synced files; a repo with scripts should have `*.sh text eol=lf` (or similar) in its own `.gitattributes`.
- Don't change the line endings of files a task doesn't touch: re-saving a whole repo makes a huge diff that hides the real change.
