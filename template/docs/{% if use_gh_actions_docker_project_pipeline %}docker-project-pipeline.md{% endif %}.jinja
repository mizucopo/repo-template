# Project Docker image pipeline

Select use_docker, use_version_management and use_gh_actions_docker_project_pipeline. Set docker_registry, project_name and DOCKERHUB_TOKEN. This Docker Hub pipeline is exclusive with other publication workflows and the standard Docker quality workflow. Setup, numbering and recovery follow [release.md](release.md).

## Declaration

`.github/release.json` declares the version sources and the `extended` image with its immutable tag. The mutable `latest` alias does not participate in number collisions. The workflow starts on pushes to `main` regardless of changed paths and supports manual runs from `main`. Publication requires the latest eligible squash-merged PR to meet the classification rules in [CONTRIBUTING.md](../CONTRIBUTING.md#リリース分類).

The generated `release_paths` lists release plan inputs, including the selected runtime's version sources. Declare project-owned Dockerfiles and hooks as exact paths with the Copier answer `docker_project_release_paths`. See [upstream-revision migration](release.md#upstream-revision-への更新) for existing projects.

For an upstream version, select `docker_project_version_scheme=upstream-revision`.
The default revision path is `revision`. A missing revision or `r0` emits no
revision suffix. Set `docker_project_upstream_version_format=semver-python` for
upstream tags such as `3.9.6-python3.14`. The fixed image tag includes the
upstream version and any revision suffix. The pipeline also promotes a stable
publication to `latest`. The optional `docker_release_tag_prefix=v` applies to
the Git tag only.

For a Docker Hub migration only, `use_dockerhub_legacy_token=true` accepts the old repository credential name when the canonical one is unset. Keep this off by default and revert after separately provisioning the canonical secret. PR quality hooks receive neither credential.

## Declarative build with automatic numbering

For an existing single-image project with automatic upstream-revision numbering,
use `docker_project_build` with the `extended` image. The same builder uses the
numbered checkout and frozen plan, without changing numbering, main push,
manual dispatch, immutable tags, recovery, or the stable Latest promotion.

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
```

The common pipeline checks and builds the image, runs the smoke argv entries,
and stages the tested image. After validation it issues the Git tag, promotes the verified digest to the immutable image tag, and verifies that tag. A thin optional `verify_script` may
assert product inputs that cannot be represented as a fixed Dockerfile line; it
receives the exact version as its first argument and runs before quality builds
without publication tokens. Declare it and the Dockerfile in
`docker_project_release_paths`. It must not build or publish images.
Once migrated, remove the former full build/publish hook from the project.

The GitHub Release includes a single generated Docker Images section with the
Docker Hub link and a `docker pull` command for the immutable tag. Set
`notes.introduction` to include project prose.

## Project hook

Add .github/scripts/docker-image-project.sh. It remains project-owned. The current PR hook is used by read-only PR CI; the exact numbering commit's hook is used for release.

| Operation              | Behavior                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------- |
| quality                | Build checks, local build and smoke tests; nonzero on failure. No publication secrets in PR CI. |
| publish NAME IMAGE_REF | Verify the named image and push it to the supplied candidate reference.                         |
| notes                  | Write nonempty release notes to stdout.                                                         |

IMAGE_REPOSITORY is namespace/repository. DOCKER_RELEASE_PLAN points to the resolved JSON containing release_tag, images, latest_image and release_paths. Hooks do not number versions. The n8n example in docs/examples shows how to pass build arguments.

The build uses a numbered candidate SHA. The common workflow records the staged digests in the official Git tag after checks pass, then assigns those digests to the delivery tags. Same-commit image ownership markers and the recorded digests permit partial publication to resume. Markers remain while publication is incomplete or partially fails. After publication and any required Latest promotion succeed, cleanup saves verified ownership evidence in the Release body and reads it back before deleting the `refs/heads/automation/docker-images/<image-tag>` refs.

Rerunning the original run after cleanup validates the numbering commit/tag and publication plan. Markers are recreated only when the completed Release's evidence exactly matches the release SHA and every image's destination and current registry digest. Missing, invalid or mismatched evidence, missing images, or registry/API lookup failures stop recovery. Existing images are reused without rebuilding or pushing them again. Recovery details follow [release.md](release.md).

Image checks share the release controller's Registry manifest lookup; only post-publish verification retries temporary manifest absence with the documented bounded policy. A public Release with missing images is an inconsistency, not a request to replace published content.
