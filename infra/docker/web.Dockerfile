# 前端多阶段构建（服务器上构建，适配 x86_64）
#
# 原则同 API：功能优先。慢用镜像加速解决，不削减依赖。
# Node 源较慢，使用国内镜像（实测提升明显）。

FROM node:22-alpine@sha256:0a7108bf6c7bf5de370ffb1a3ed6be93d405b43ff159f681a8d18c0e2bc2e402 AS builder

ARG NPM_REGISTRY=https://registry.npmmirror.com
ENV NPM_CONFIG_REGISTRY=${NPM_REGISTRY}

WORKDIR /build

# 依赖层单独缓存：依赖声明或锁定清单变化时才重装
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY apps/web/ .
RUN npm run build


FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10 AS runtime

RUN sed -i 's|deb.debian.org/debian|mirrors.aliyun.com/debian|g' \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || true
RUN test -f /usr/share/zoneinfo/Asia/Shanghai || apk add --no-cache tzdata

ENV TZ=Asia/Shanghai

# SPA 静态资源 + history 回退
COPY infra/nginx/web.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /build/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

ARG SOURCE_REVISION=unknown
ARG SOURCE_MANIFEST_SHA256=unknown
LABEL org.opencontainers.image.revision=$SOURCE_REVISION \
      io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256
