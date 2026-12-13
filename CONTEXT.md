# Repository Template

## Language

**Template option**: A Copier answer controlling generated project capabilities.

**Runtime support**: The generated source layout, tool configuration and quality gate for Python, Rust, Chrome Extension or Tauri.

**Python application runtime support**: Editable installation with project-owned build configuration, flat modules or regular Python packages, and project-owned type stubs.

**Copier-managed codebase**: Generated configuration and source updated through Copier three-way merge. Project-specific implementation remains in the destination project.

**Project-owned branding asset**: An initially generated icon owned by the destination after creation; later updates preserve its changes and deletion.

**Codebase update**: copier update merges the current template revision with project evolution and exposes conflicts for review.

**Quality gate**: The project's repeatable local and CI verification command.

**Project version management**: Maintained package/manifest version metadata. Publication is a separate optional capability.

**Version source**: Declared project data used for numbering and release metadata.

**Numbering commit**: A commit updating only declared version and lockfile fields. Its parent is the collected source on main, and its trailers identify the source, run, tag, version and PRs.

**Completed Docker image ownership receipt**: A Release body record binding its numbering SHA and immutable image declarations to registry digests. Serialized cleanup retains and reads back this evidence only after publication and required Latest promotion succeed, then removes exact ownership refs with SHA leases. A missing ref can be restored only after that receipt matches the complete plan and live digests.

**Rerunnable release**: Publication of the numbering commit whose tag and existing deliverables are checked before resuming missing work. Completed releases remain immutable.

**Docker release**: A root Dockerfile is checked on native AMD64 and ARM64 runners. One Buildx invocation publishes both platforms under a single candidate digest before tag finalization. Version schemes determine numbering independently of the build.

**Homebrew Tap notification**: Optional notification after a completed stable Tauri release. The separate Tap verifies assets and publishes Casks.

## Release policy

Generated CONTRIBUTING.md is the sole prose authority for publication policy, release-classification criteria, label/no-publication policy and maintainer labeling for contributors without label permissions. Human PR instructions, AGENTS.md and release documentation point to it. Ordinary read-only test/lint CI still runs before squash merge. Actions verifies the latest PR merged on main and requires its classification to number and publish current main. Upstream-revision uses the same classification check and preserves the upstream version with revision numbering. The next classified PR that qualifies for publication includes earlier unpublished changes. Actions determines PR merge order from main ancestry and merge events. Without a new merged PR, no new number is allocated.

The standard GITHUB_TOKEN atomically pushes a numbering commit and its annotated tag. Tauri always writes the version to main and retains previous tag-only numbering history. Standard Python releases on protected main store the numbering commit under its annotated tag and preserve the source on the first-parent history of main. Subsequent jobs check out the numbering commit and build, validate, and publish in the same run. Standard Python releases record the main protection decision on the candidate. A run ID identifies the same commit on rerun. Remote state is checked after uncertain push results, and old runs cannot roll back latest.

CI definitions are accepted through ordinary PR review. No separate CI admission, App controller, candidate sandbox, signed publication plan or bootstrap protocol is generated. Project publication credentials are scoped to the jobs that need them; PR CI receives read-only permissions and no secrets.

Generated docs/release.md owns setup and recovery instructions. This repository changes template source; downstream setup, credentials, protection settings and actual publication are separate work.
