# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# BizOps Agentic Operations Platform - production image (built by GitHub Actions,
# pushed to OCI Container Registry, run on OKE).
# Multi-stage: dependencies are compiled in a builder stage; the runtime stage holds
# only the virtualenv + app code and runs as a non-root user with a read-only root FS.
# ---------------------------------------------------------------------------
ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

FROM python:${PYTHON_VERSION}-slim AS runtime
ARG VERSION=dev
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="bizops-agentic" \
      org.opencontainers.image.description="Agentic AI business-operations platform with guardrails" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.licenses="MIT"
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    CREWAI_TELEMETRY_OPT_OUT=true OTEL_SDK_DISABLED=true \
    BIZOPS_LOG_FORMAT=json \
    BIZOPS_DB_PATH=/data/bizops.db \
    BIZOPS_ARCHIVE_DIR=/data/archive \
    HOME=/tmp \
    PORT=8000 WEB_CONCURRENCY=2 \
    APP_VERSION=${VERSION}
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin bizops \
 && mkdir -p /data && chown 10001:10001 /data
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 app ./app
COPY --chown=10001:10001 dashboard ./dashboard
COPY --chown=10001:10001 sql ./sql
COPY --chown=10001:10001 run.py ./
USER 10001
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health',timeout=4)" || exit 1
# --proxy-headers: the app sits behind OCI API Gateway / Load Balancer (real client IP + scheme)
CMD ["sh", "-c", "exec uvicorn app.api:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips='*' --no-server-header"]
