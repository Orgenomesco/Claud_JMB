# Imagen única para la web y el job (SPEC §10, AGENTS Fase 5).
# Construir desde app/:  docker build -t planificador:latest .

FROM python:3.12-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
RUN python -m venv /opt/venv
COPY requirements.lock .
# Un CA propio (proxy corporativo) puede pasarse como secreto de BuildKit; no queda en la imagen:
#   docker build --secret id=pipca,src=/ruta/ca.crt .
COPY pyproject.toml .
COPY planner ./planner
RUN --mount=type=secret,id=pipca,required=false \
    if [ -f /run/secrets/pipca ]; then export PIP_CERT=/run/secrets/pipca; fi; \
    /opt/venv/bin/pip install --require-virtualenv -r requirements.lock \
 && /opt/venv/bin/pip install --require-virtualenv --no-deps .

FROM python:3.12-slim-bookworm
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLANNER_DATA_DIR=/data \
    PLANNER_STATIC_DIR=/app/static
RUN groupadd --system --gid 10001 planner \
 && useradd --system --uid 10001 --gid planner --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin planner \
 && mkdir -p /data /backups && chown planner:planner /data /backups && chmod 700 /data /backups
COPY --from=build /opt/venv /opt/venv
COPY --chown=root:root static /app/static
WORKDIR /app
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/livez', timeout=2).status == 200 else 1)"]
# Web por defecto; el job usa la misma imagen con `planner-job`.
# Sin log de acceso de uvicorn (la app registra su propio acceso sin ids ni contenido).
CMD ["uvicorn", "planner.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--no-proxy-headers"]
