FROM python:3.14.10-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir copier==9.17.1 \
    && git config --system --add safe.directory /inputs/repo \
    && git config --system --add safe.directory /inputs/canonical
COPY __init__.py github.py worker.py /app/policy_app/
ENV PYTHONPATH=/app HOME=/tmp GIT_CONFIG_GLOBAL=/dev/null
WORKDIR /tmp
USER 65532:65532
ENTRYPOINT ["python", "-m", "policy_app.worker"]
