# 将已完整测试的前端产物直接装入运行镜像，不再次安装依赖或编译。
ARG TESTED_WEB_IMAGE
FROM ${TESTED_WEB_IMAGE} AS tested

FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10 AS runtime
RUN test -f /usr/share/zoneinfo/Asia/Shanghai || apk add --no-cache tzdata
ENV TZ=Asia/Shanghai
COPY infra/nginx/web.conf /etc/nginx/conf.d/default.conf
RUN rm -rf /usr/share/nginx/html && mkdir -p /usr/share/nginx/html
COPY --from=tested /build/dist /usr/share/nginx/html
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

ARG SOURCE_REVISION=unknown
ARG SOURCE_MANIFEST_SHA256=unknown
LABEL org.opencontainers.image.revision=$SOURCE_REVISION \
      io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256
