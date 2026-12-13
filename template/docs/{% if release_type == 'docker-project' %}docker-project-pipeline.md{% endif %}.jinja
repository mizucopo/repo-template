# Project Docker image pipeline

Select use_docker and release_type=docker-project. Set docker_registry, project_name and DOCKERHUB_TOKEN. This Docker Hub pipeline is exclusive with other publication workflows and the standard Docker quality workflow. Setup, numbering and recovery follow [release.md](release.md).

The generated workflows are `.github/workflows/docker-quality-checks.yml`
and `.github/workflows/docker-release.yml`. Update any references to the
former `docker-project-*.yml` files when upgrading.

## Declaration

`.github/release.json` declares the version sources and the `extended` image with its immutable tag. The mutable `latest` alias does not participate in number collisions. The workflow starts on pushes to `main` regardless of changed paths and supports manual runs from `main`. Publication requires the latest eligible squash-merged PR to meet the classification rules in [CONTRIBUTING.md](../CONTRIBUTING.md#リリース分類).

PR checks and publication resolve `release_paths` against the same Git tree as
`.github/release.json`. For upstream numbering, `resolve_project_inputs` adds
the declared Dockerfiles, optional verification script and build declaration to
the version sources, revision and policy file. The hook variant includes
`Dockerfile` and `.github/scripts/docker-image-project.sh`. Historical numbered
commits keep their recorded inputs. See [upstream-revision migration](release.md#upstream-revision-への更新).

For an upstream version, select `docker_version_scheme=upstream-revision`.
The default revision path is `revision`. A missing revision or `r0` emits no
revision suffix. Set `docker_version_scheme=upstream-revision-python` for
upstream tags such as `3.9.6-python3.14`. The fixed image tag includes the
upstream version and any revision suffix. The pipeline also promotes a stable
publication to `latest`. New Git tags use the same version without a `v` prefix.

The PR classification job is `release-classification`. Use this name in required checks and external automation. PR quality hooks do not receive Docker Hub credentials.

## Declarative build with automatic numbering

For automatic upstream numbering with a plain `version` file, commit
`.github/docker-project-build.json` with the `extended` image. Copier leaves this
file under project ownership. Keep the existing JSON when upgrading and restore
it from Git before updating if it is missing. Edit the JSON directly for future
build changes. Commit exactly one of this declaration and the project hook.
The PR and release jobs validate the same declaration before using it.
Omit `context` or use `.` so every build uses the shared root `.dockerignore`.
Upstream numbering uses the `docker-quality-checks` job, including projects
using the legacy hook. When migrating a hook, update any required check
named `docker-project-quality-checks`. SemVer projects retain that name.

```json
{
  "shellcheck": true,
  "verify_script": "scripts/verify-image-inputs.sh",
  "images": {
    "extended": {
      "dockerfile": "Dockerfile",
      "platform": "linux/amd64",
      "check": true,
      "args": { "UPSTREAM_VERSION": { "version": true } },
      "smoke": [["/bin/sh", "-ec", "runtime --version"]]
    }
  }
}
```

The common pipeline checks and builds the image and runs the declared smoke commands.
When `tests/docker_smoke.sh` exists, PR and release checks also run
`bash tests/docker_smoke.sh IMAGE` with the built image name and, when declared,
`DOCKER_DEFAULT_PLATFORM`. A failure stops the job before publication.
The release job stages the tested image. After validation it issues the Git tag, promotes the verified digest to the immutable image tag, and verifies that tag. A thin optional `verify_script` may
assert product inputs that cannot be represented as a fixed Dockerfile line; it
receives the exact version as its first argument and runs before quality builds
without publication tokens. The pipeline tracks its path automatically. It must not build or publish images.
Once migrated, remove the former full build/publish hook from the project.

The GitHub Release includes a single generated Docker Images section with the
Docker Hub link and a `docker pull` command for the immutable tag. Set
`notes.introduction` to include project prose.

## Project hook

For SemVer or a project that needs a custom build, commit `.github/scripts/docker-image-project.sh` and omit the JSON declaration. The hook remains project-owned. The current PR hook is used by read-only PR CI; the exact numbering commit's hook is used for release.

| Operation              | Behavior                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------- |
| quality                | Build checks, local build and smoke tests; nonzero on failure. No publication secrets in PR CI. |
| publish NAME IMAGE_REF | Verify the named image and push it to the supplied candidate reference.                         |
| notes                  | Write nonempty release notes to stdout.                                                         |

IMAGE_REPOSITORY is namespace/repository. DOCKER_RELEASE_PLAN points to the resolved JSON containing release_tag, images, latest_image and release_paths. Hooks do not number versions. The n8n example in docs/examples shows how to pass build arguments.

The build uses a numbered candidate SHA. The common workflow records the staged digests in the official Git tag after checks pass, then assigns those digests to the delivery tags. Same-commit image ownership markers and the recorded digests permit partial publication to resume. Markers remain while publication is incomplete or partially fails. After publication and any required Latest promotion succeed, cleanup saves verified ownership evidence in the Release body and reads it back before deleting the `refs/heads/automation/docker-images/<image-tag>` refs.

Rerunning the original run after cleanup validates the numbering commit/tag and publication plan. Markers are recreated only when the completed Release's evidence exactly matches the release SHA and every image's destination and current registry digest. Missing, invalid or mismatched evidence, missing images, or registry/API lookup failures stop recovery. Existing images are reused without rebuilding or pushing them again. Recovery details follow [release.md](release.md).

Image checks share the release controller's Registry manifest lookup; only post-publish verification retries temporary manifest absence with the documented bounded policy. A public Release with missing images is an inconsistency, not a request to replace published content.
