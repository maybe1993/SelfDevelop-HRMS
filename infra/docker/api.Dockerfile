# 多阶段构建：API / Worker 共用镜像
#
# 优化要点（针对 4vCPU 共享型实例）：
#   1. **不装 build-essential**。本项目依赖均有 manylinux x86_64 预编译 wheel，
#      装编译器会额外拉取约 500MB 构建链，在共享 CPU 上构建极慢。
#      若将来引入无 wheel 的依赖，需再在 builder 阶段加编译工具。
#   2. builder 只装依赖，runtime 不带编译链，镜像更小、攻击面更小。
#   3. 非 root 运行。

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY apps/api/requirements.txt ./requirements.txt

# --only-binary=:all: 强制使用预编译 wheel；若无 wheel 直接失败，
# 而不是悄悄回落到源码编译（那会拖慢构建并掩盖依赖问题）。
RUN pip install --no-cache-dir --prefix=/install --only-binary=:all: -r requirements.txt


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PIP_NO_CACHE_DIR=1

# curl 用于容器健康检查；tzdata 固定时区
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl tzdata \
    && rm -rf /var/lib/apt/lists/*

# 非 root 运行
RUN groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app

COPY --from=builder /install /usr/local
COPY apps/api/app ./app
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/alembic ./alembic

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]