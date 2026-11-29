# Project Docker image pipeline

Select use_docker, use_version_management and use_gh_actions_docker_project_pipeline. Set docker_registry, docker_image_name and DOCKERHUB_TOKEN. This Docker Hub pipeline is exclusive with other publication workflows and the standard Docker quality workflow. Setup, numbering and recovery follow [release.md](release.md).

## Declaration

.github/release.json declares version sources and publication. Ordered images each have a unique name and immutable tag. latest_image selects a listed image, or null disables promotion. Mutable aliases do not participate in number collisions. release_paths describes inputs; by default it does not filter publication. With automatically numbered upstream-revision, current main is published whenever a new squash-merged PR is available, including documentation-only changes, without classification labels. SemVer and Chrome retain their classification policy in [CONTRIBUTING.md](../CONTRIBUTING.md#リリース分類).

The generated release_paths contains the selected runtime's version sources. Declare project-owned Dockerfiles and hooks as exact paths with the Copier answer docker_project_release_paths. See [upstream-revision migration](release.md#upstream-revision-への更新) for existing projects.

For an upstream version, select `docker_project_version_scheme=upstream-revision`; the default revision path is `revision`, and missing or r0 emits no revision suffix. The default single image supports the existing Latest flow. Select `docker_project_release_layout=base-process` to generate the ordered base/process pair, compatible name suffixes, and no Latest promotion. `docker_release_tag_prefix=v` applies only to the GitHub tag, not the images.

For existing worker-style projects that intentionally supply the release number, select `docker_project_authored_revision=true` with `docker_project_filter_release_push=true` and enumerate actual input paths. Automatic runs require pending release input changes, measured from the last frozen plan (or the filtered profile's rollout for the first release). Controller-only pushes can wake the workflow to recover a queued input change but do not by themselves publish. Explicit main dispatch remains available; no classification label or auto-increment is used in authored mode. The shared controller still atomically freezes a numbering commit and tags with identical source bytes, then reuses it on retries. A manual run may resume the current frozen plan. Legacy upstream tag identifiers such as `3.9.5-python3.14` retain the regular, non-Latest GitHub Release classification in this mode. Occupied tags or images are not reassigned.

For a Docker Hub migration only, `use_dockerhub_legacy_token=true` accepts the old repository credential name when the canonical one is unset. Keep this off by default and revert after separately provisioning the canonical secret. PR quality hooks receive neither credential.

Example plan for the automatically numbered upstream version with two images:

```json
{
  "release_tag": "{version}{revision_suffix}",
  "github_release": true,
  "images": [
    {
      "name": "base",
      "repository": "owner/worker",
      "registry": "dockerhub",
      "tag": "{version}-base{revision_suffix}",
      "aliases": []
    },
    {
      "name": "process",
      "repository": "owner/worker",
      "registry": "dockerhub",
      "tag": "{version}-process{revision_suffix}",
      "aliases": []
    }
  ],
  "latest_image": null,
  "release_paths": [
    "version",
    "revision",
    "images/base/Dockerfile",
    "images/process/Dockerfile",
    ".github/scripts/docker-image-project.sh"
  ]
}
```

## Declarative build and source-tag release

For an authored base/process project, set `docker_project_build` as Copier data to use
the shared build, duplicate-tag and release workflows without a project hook.
Keep the Dockerfiles and publication input paths as project data. Example:

```yaml
docker_project_build:
  version_forbidden_prefix: upstream-
  shellcheck: true
  images:
    base:
      dockerfile: images/base/Dockerfile
      check: true
      args:
        UPSTREAM_VERSION: { version: true }
      dockerfile_contains: ["postgresql-client"]
      smoke: [[test, -x, /usr/bin/psql]]
    process:
      dockerfile: images/process/Dockerfile
      args:
        BASE_IMAGE: { image: base }
      smoke: [[docker, --version]]
  notes:
    heading: Worker Images
    labels: { base: Base Worker Image, process: Process Worker Image }
```

Declare both Dockerfiles in `docker_project_release_paths`, plus any other
product data that should trigger publication. The shared build verifies the
declaration and populates build arguments using the committed plain version or
an earlier image's reference. The quality check builds and tests images locally
in order; it does not push and receives no registry credentials. The separate
read-only tag check checks only PRs to main that change release inputs. It
rejects occupied tags without taking ownership or allocating a fresh value.

The source-tag workflow runs on release-input changes on main or explicit main
dispatch. A declaration added on migration by itself does not publish; later
edits to the declaration are release inputs. Do not change version, revision or
Dockerfiles in the migration PR if you do not intend to publish. The existing
`version` and `revision` are authoritative. A missing or blank revision has no suffix;
an explicit `r0` retains its suffix. No changes are pushed to main and no
Latest is promoted. Immutable images are built and pushed in declaration
order before the annotated Git tag is created on the triggering commit.

A partial run may be rerun with the same commit and revision. Existing image
tags before Git tagging must have ownership markers for that exact source;
a different owner is rejected without replacing any image. After the exact
Git tag exists, the workflow verifies both immutable images before completing a
missing GitHub Release. A completed release is never rebuilt or rewritten. If
a legacy release is running, finish it before switching the workflow. Repair a
stale partial legacy release via its original run first. The migration replaces
local build, PR tag and publication workflows; remove their old exception
entries rather than carrying them over.

## Declarative build with automatic numbering

For an existing single-image project with automatic upstream-revision numbering,
use `docker_project_build` with the `extended` image. The same builder uses the
numbered checkout and frozen plan, without changing numbering, main push,
manual dispatch, immutable tags, recovery, or the stable Latest promotion.
Do not opt into authored revision or release-input filtering just to migrate
build logic; a docs-only squash merge must still publish if that is the existing
policy.

```yaml
docker_release_classification_job: check # Optional: preserve a legacy check name.
docker_project_release_paths: [Dockerfile, scripts/verify-image-inputs.sh]
docker_project_build:
  shellcheck: true
  verify_script: scripts/verify-image-inputs.sh
  images:
    extended:
      dockerfile: Dockerfile
      platform: linux/amd64
      check: true
      args:
        UPSTREAM_VERSION: { version: true }
      smoke: [[/bin/sh, -ec, "runtime --version"]]
  notes:
    labels: { extended: Extended image }
```

The common pipeline checks and builds the image, runs the smoke argv entries,
publishes and verifies the immutable tag, and renders release notes. A thin
optional `verify_script` may assert product inputs that cannot be represented as
a fixed Dockerfile line; it receives the exact version as its first argument and
runs before quality builds without publication tokens. Declare it and the
Dockerfile in `docker_project_release_paths`. It must not build or publish images.
Once migrated, remove the former full build/publish hook from the project.

## Project hook

Add .github/scripts/docker-image-project.sh. It remains project-owned. The current PR hook is used by read-only PR CI; the exact numbering commit's hook is used for release.

| Operation              | Behavior                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------- |
| quality                | Build checks, local build and smoke tests; nonzero on failure. No publication secrets in PR CI. |
| publish NAME IMAGE_REF | Build/push the named image to the supplied reference. Follow declaration order.                 |
| notes                  | Write nonempty release notes to stdout.                                                         |

IMAGE_REPOSITORY is namespace/repository. DOCKER_RELEASE_PLAN points to the resolved JSON containing release_tag, images, latest_image and release_paths. Hooks do not number versions. Example n8n/worker hooks in docs/examples show build arguments and dependent images.

The numbering tag exists before building. Same-commit image ownership markers and registry digests permit partial publication to resume; unknown ownership stops publication. Markers remain while publication is incomplete or partially fails. After publication and any required Latest promotion succeed, cleanup saves verified ownership evidence in the Release body and reads it back before deleting the `refs/heads/automation/docker-images/<image-tag>` refs.

Rerunning the original run after cleanup validates the numbering commit/tag and publication plan. Markers are recreated only when the completed Release's evidence exactly matches the release SHA and every image's destination and current registry digest. Missing, invalid or mismatched evidence, missing images, or registry/API lookup failures stop recovery. Existing images are reused without rebuilding or pushing them again. Recovery details follow [release.md](release.md).

Image checks share the release controller's Registry manifest lookup; only post-publish verification retries temporary manifest absence with the documented bounded policy. A public Release with missing images is an inconsistency, not a request to replace published content.
