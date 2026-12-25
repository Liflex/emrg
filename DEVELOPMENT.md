# Developing the Liflex fork

Start with [the owner rules](AGENTS.md), [architecture](docs/fork-architecture.md)
and [acceptance procedures](docs/fork-acceptance.md). Work in a detached proposal
tree or a topic branch. Keep history and profiles outside source control.
Run focused tests on synthetic installations. Review the exact base, changes and
affected modules. Only the owner approves activation and any later publication.
Never merge the fork's private state or module history into an upstream contribution.

The original project's developer guide is available
[at the common base](https://github.com/argszero/emrg/blob/93e129a4e1d25f145700d63b1e807b2035ddbde6/DEVELOPMENT.md).

For the full original comparison run `uv run --no-sync pytest tests/ -v` with Git Bash
on PATH. Use `uv run --no-sync python scripts/check-workflows.py` for the local
actionlint check. Exit 2 means the check was unavailable and is never a pass.

For the gates that load a sibling by file path, a failed import must produce an
explicit measurement error. Keep these diagnostics separate from a failed assertion.
