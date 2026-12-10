# Repository Template

## Language

**Template option**: A Copier answer controlling generated project capabilities.

**Runtime support**: The generated source layout, tool configuration and quality gate for Python, Rust, Chrome Extension or Tauri.

**Python application runtime support**: Directly executed modules at the src root by default, with optional editable installation and project-owned build configuration.

**Copier-managed codebase**: Generated configuration and source updated through Copier three-way merge. Project-specific implementation remains in the destination project.

**Project-owned branding asset**: An initially generated icon owned by the destination after creation; later updates preserve its changes and deletion.

**Codebase update**: copier update merges the current template revision with project evolution and exposes conflicts for review.

**Quality gate**: The project's repeatable local and CI verification command.

**Project version management**: Maintained package/manifest version metadata. Publication is a separate optional capability.

**Version source**: Declared project data used for numbering and release metadata.

**Numbering commit**: A commit updating only declared version and lockfile fields. Its parent is the collected source on main, and its trailers identify the source, run, tag, version and PRs.

**Completed Docker image ownership receipt**: A Release body record binding its numbering SHA and immutable image declarations to registry digests. Serialized cleanup retains and reads back this evidence only after publication and required Latest promotion succeed, then removes exact ownership refs with SHA leases. A missing ref can be restored only after that receipt matches the complete plan and live digests.

**Rerunnable release**: Publication of the numbering commit whose tag and existing deliverables are checked before resuming missing work. Completed releases remain immutable.

**Project Docker image pipeline**: Shared numbering, image ownership checks and publication for a single Docker Hub image using a build declaration or project-owned quality, publish and notes hooks.

**Homebrew Tap notification**: Optional notification after a completed stable Tauri release. The separate Tap verifies assets and publishes Casks.

## Release policy

Generated CONTRIBUTING.md is the sole prose authority for scheme-specific publication policy, release-classification criteria, label/no-publication policy and maintainer labeling for contributors without label permissions. Human PR instructions, AGENTS.md and release documentation point to it. Ordinary read-only test/lint CI still runs before squash merge. Actions verifies the latest PR merged on main to deterministically number and publish current main without AI. SemVer and Chrome use that PR's classification. Upstream-revision publishes current main whenever a new squash-merged PR is available, including documentation-only changes, without classification labels or a release_paths diff filter, and preserves the upstream version with revision numbering. Earlier unpublished PR classifications are neither aggregated nor required. Main ancestry and the PR's merge event determine the selected PR, not its creation time; unmerged PRs and numbering commits are excluded. Without a new merged PR, no new number is allocated.

The standard GITHUB_TOKEN atomically pushes a numbering commit and its annotated tag. The optional tag modes for Tauri and standard Python releases store the numbering commit under its annotated tag and preserve the source on the first-parent history of main. Subsequent jobs check out the numbering commit and build, validate, and publish in the same run. A run ID identifies the same commit on rerun. Remote state is checked after uncertain push results, and old runs cannot roll back latest.

CI definitions are accepted through ordinary PR review. No separate CI admission, App controller, candidate sandbox, signed publication plan or bootstrap protocol is generated. Project publication credentials are scoped to the jobs that need them; PR CI receives read-only permissions and no secrets.

Generated docs/release.md owns setup and recovery instructions. This repository changes template source; downstream setup, credentials, protection settings and actual publication are separate work.
