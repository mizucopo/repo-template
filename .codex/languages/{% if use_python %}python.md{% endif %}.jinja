# Python guidance

For a new project, create and commit `uv.lock` with `uv lock`. Then run the
Python quality gate from the repository root:

```bash
uv run --frozen task check
```

Apply automatic Ruff fixes separately with `uv run task fix`, then rerun the non-mutating check.

## Ownership in pyproject.toml

- **Template:** Ruff, mypy, pytest and Taskipy quality configuration; the shared
  tool requirements in `dependency-groups.dev` (including group includes). Make
  changes to the baseline in repo-template, not by copying another QA configuration.
- **Project:** runtime requirements and domain-specific development requirements
  (including stubs), metadata, release version, build backend, and `uv.lock`.
  Use Copier answers for the following existing quality and packaging choices,
  rather than editing the managed keys.

| Copier answer                                                        | Effect                                                                                                                |
| -------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `python_mypy_import_root`                                            | For applications, `src` (default) for flat modules or `repository` for qualified `src.*` imports.                     |
| `python_mypy_explicit_package_bases=false`                           | Preserve normal mypy package discovery for an existing `__init__.py` layout that requires it.                         |
| `python_application_editable=true`                                   | Set `tool.uv.package` for an existing editable application without changing the build backend.                        |
| `python_pytest_coverage_minimum`                                     | An integer floor of 1–100 adds pytest-cov and terminal/HTML reports for `src`. Omit or set 0 for no coverage options. |
| `python_pytest_strict_markers=true` / `python_pytest_markers`        | Require registered markers and supply a list of marker names with optional descriptions.                              |
| `python_pytest_test_prefix_only=true` / `python_pytest_verbose=true` | Preserve an existing `test_*.py` discovery rule and/or verbose output.                                                |
| `python_ruff_extra_test_ignores`                                     | Preserve selected test-only `ARG` or `SIM117` exceptions. They do not affect product code.                            |

Do not use both import roots together: mypy can discover the same module twice.

For a new project that doesn't use decouple or requests, set
`python_include_legacy_stub_dependencies=false` on `copier copy`. The default
retains the two historically generated requirements for compatibility. To opt
out in an existing project, first verify it no longer needs those requirements,
then follow the Copier update procedure in `AGENTS.md`, adding
`-d python_include_legacy_stub_dependencies=false`.
Review `pyproject.toml`, update the lockfile only if requirements changed, and
run the frozen quality gate. Do not hand-edit `.copier-answers.yml` or use
`copier recopy` for routine updates.
