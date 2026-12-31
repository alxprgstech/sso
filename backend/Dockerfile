# syntax=docker/dockerfile:1
FROM python:3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e AS builder

WORKDIR /src
COPY requirements-build-lock-hashed.txt /tmp/requirements-build-lock-hashed.txt
RUN --mount=type=cache,id=sso-pip-build,target=/root/.cache/pip,sharing=locked \
    pip install --require-hashes -r /tmp/requirements-build-lock-hashed.txt && pip check
COPY backend /src/backend
COPY VERSION /src/VERSION
ARG ALX_BUILD_SHA
RUN ALX_BUILD_SHA="$ALX_BUILD_SHA" python -c 'import json,os,pathlib,re; v=pathlib.Path("VERSION").read_text().strip(); s=os.environ["ALX_BUILD_SHA"]; assert re.fullmatch("[a-f0-9]{40}",s), "Supply verified ALX_BUILD_SHA"; pathlib.Path("backend/app/_build_info.json").write_text(json.dumps(dict(version=v,commit_sha=s,release=f"alxprgs-sso@{v}+{s}")))' \
    && python -m build --wheel --no-isolation --outdir /wheels backend

FROM python:3.13.18-alpine3.24@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apk upgrade --no-cache && apk add --no-cache ca-certificates

COPY requirements-runtime-lock-hashed.txt /tmp/requirements-runtime-lock-hashed.txt
RUN --mount=type=cache,id=sso-pip,target=/root/.cache/pip,sharing=locked \
    pip install --require-hashes -r /tmp/requirements-runtime-lock-hashed.txt \
    && addgroup -S -g 10001 sso && adduser -S -D -H -u 10001 -G sso sso
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-deps --no-build-isolation /wheels/*.whl \
    && pip check \
    && pip uninstall --yes pip setuptools wheel \
    && rm -rf /wheels
COPY backend/alembic /app/alembic
COPY backend/alembic.ini /app/alembic.ini
LABEL tech.alxprgs.runtime-settings-validation="alxprgs.runtime-settings-validation/v1"
USER 10001:10001

EXPOSE 8000

# BusyBox wget exists in the pinned Alpine base. The previous probe started a
# fresh interpreter and imported app.config, which cost seconds of CPU per
# minute; a native HTTP probe keeps the same Host/readiness contract.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null -T 3 --header="Host: ${BASE_URL#*://}" http://127.0.0.1:8000/health/live || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
