# 多阶段构建：API / Worker 共用镜像
#
# 设计原则：**功能与正确性优先**。
# 服务器构建慢属于基础设施问题，不应通过削减依赖能力（如禁用源码编译）
# 来"优化"——否则等于为了构建速度牺牲系统的可扩展性。
# 慢的正确解法是构建缓存与后台构建，而不是让镜像装不上该装的依赖。

FROM python:3.12-slim@sha256:02108f5d322dd89f1c9e552442c25acb0543dfdbc455693a5599624f20d9155d AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 使用国内 apt 镜像加速（实测：阿里云 1.25MB/s vs deb.debian.org 77KB/s，约 16 倍）。
# 这是**网络源**层面的加速，不改变任何依赖能力或版本约束。
RUN sed -i 's|deb.debian.org/debian|mirrors.aliyun.com/debian|g; \
            s|security.debian.org/debian-security|mirrors.aliyun.com/debian-security|g' \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || \
    sed -i 's|deb.debian.org/debian|mirrors.aliyun.com/debian|g' /etc/apt/sources.list

WORKDIR /build

# 使用国内 PyPI 镜像加速（实测：阿里云 2.16MB/s vs 官方 139KB/s，约 15 倍）。
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=mirrors.aliyun.com

# 预装编译工具链：多数依赖有预编译 wheel，但不应把"必须没有编译工具"
# 当作前提。遇到无 wheel 的依赖时应能正常从源码构建，而不是直接失败。
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/requirements.txt apps/api/constraints.txt ./

# 正常安装，允许在必要时回落到源码编译。不加 --only-binary 限制。
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


FROM python:3.12-slim@sha256:02108f5d322dd89f1c9e552442c25acb0543dfdbc455693a5599624f20d9155d AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PIP_NO_CACHE_DIR=1

# 同样使用 apt 镜像加速（与 builder 一致）
RUN sed -i 's|deb.debian.org/debian|mirrors.aliyun.com/debian|g; \
            s|security.debian.org/debian-security|mirrors.aliyun.com/debian-security|g' \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || true

# curl 用于容器健康检查；tzdata 固定时区
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl tzdata \
    && rm -rf /var/lib/apt/lists/*

# 非 root 运行
RUN groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app

# 依赖来自 builder；运行阶段不带编译链（镜像更小、攻击面更小）
COPY --from=builder /install /usr/local
COPY apps/api/app ./app
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/alembic ./alembic

# 打包目录可能只允许所有者读取；运行账号仍须能读取代码和迁移。
# 文件继续归 root 所有，不给运行账号写权限。
RUN chmod -R a+rX /app/app /app/alembic && chmod a+r /app/alembic.ini

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

# 应用已记录路由、状态和耗时，关闭服务器重复输出的原始请求地址。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

ARG SOURCE_REVISION=unknown
ARG SOURCE_MANIFEST_SHA256=unknown
LABEL org.opencontainers.image.revision=$SOURCE_REVISION \
      io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256
