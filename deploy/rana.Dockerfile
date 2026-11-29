# syntax=docker/dockerfile:1
# 新内核镜像：rana（OpenAI Agents SDK 进程内运行）
#
# 依赖来源是项目根的 pyproject.toml —— 装的是同一份依赖表，避免和本地开发漂移。
# rana 本身不走打包安装，直接拷进 /app 由 PYTHONPATH 解析（目录扁平、无子包编译）。
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build

COPY pyproject.toml ./
COPY server ./server
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install .

FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH="/app" \
    RANA_DB="/data/rana.sqlite" \
    RANA_MEMORY_DB="/data/rana_memory.sqlite" \
    RANA_TASKS_DB="/data/rana_tasks.sqlite"

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 agent \
    && useradd --uid 10001 --gid agent --no-create-home --home-dir /app agent \
    && mkdir -p /data /app \
    && chown -R agent:agent /data /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=agent:agent rana /app/rana

WORKDIR /app
USER agent
EXPOSE 8088

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/healthz', timeout=3)"]

CMD ["sh", "-c", "exec python -m uvicorn rana.api:app --host 0.0.0.0 --port 8088 --proxy-headers"]
