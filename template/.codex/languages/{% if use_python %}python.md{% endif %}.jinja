# Python guidance

From the repository root, install dependencies with `uv sync --locked`.
For a new project without `uv.lock`, run `uv lock` first and commit the lockfile.

Run lint, formatting, type checks and tests together with coverage.

```bash
uv run --frozen task check
```

Apply automatic Ruff fixes separately with `uv run task fix`, then rerun the non-mutating check.

Pytest collects `test_*.py` under `tests/` and checks markers strictly. The template
registers `unit`, `integration` and `slow`. The full suite must cover at least 80% of
`src`. See the terminal report or `htmlcov/index.html`. For a focused local run,
use `uv run pytest --no-cov -k <expression>` and rerun the full gate before merging.

## Ownership in pyproject.toml

- **Template:** Ruff, mypy, pytest and Taskipy quality configuration; the shared
  tool requirements in `dependency-groups.dev` (including group includes). Make
  changes to the baseline in repo-template, not by copying another QA configuration.
- **Project:** runtime requirements and domain-specific development requirements
  (including stubs), metadata, release version, build backend, and `uv.lock`.

uv installs the application in editable mode. Keep `[tool.uv] package = true`
and the project's build backend. Use `mypy_path = ".:stubs"` with normal package
discovery. Include `__init__.py` in package directories. Flat modules directly
under `src/` can still be imported by name.

Keep type stubs required by the application in its own development dependencies.
After upgrading, run `uv lock` if dependencies or the installation mode changed,
commit the updated `uv.lock`, and run the frozen quality gate.
