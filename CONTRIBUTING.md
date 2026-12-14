# Contributing to GromaCAD

## Branches

| Branch | What is on it |
|--------|---------------|
| `master` | Only what the maintainer has approved. Releases are built from here. |
| `develop` | Finished, tested features waiting for the maintainer's go-ahead to go into `master`. |
| `feature/<name>` | Work in progress, one branch per feature or fix (for example `feature/sheet-metal`). |

How work moves:

1. Start a feature branch from `develop`: `git switch -c feature/<name> develop`.
2. When it is finished and its tests pass, merge it into `develop` (or open a pull request into `develop`).
3. When the maintainer approves what is on `develop`, `develop` is merged into `master`.

Nothing is merged into `master` without that approval, and `master` is never force-pushed.
Platform branches that are still being brought up (such as `mac-support`) work like feature branches: they merge
into `develop` first.

The automated tests (`.github/workflows/tests.yml`) run on every push and pull request, on all branches.

## Tests

See the Tests section of the [README](README.md#tests) for what to run before merging.

## Reporting bugs

In the app, the engine menu > **Report a problem** fills in a GitHub issue with scrubbed logs.
