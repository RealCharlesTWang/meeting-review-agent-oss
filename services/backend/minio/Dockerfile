FROM alpine:3.22 AS download
RUN apk add --no-cache curl
RUN set -eu; \
    arch="$(apk --print-arch)"; \
    case "$arch" in \
      aarch64) sha256=3547e30e13a5d27946c0d6ac91e62863ec55268258d3909e2be2d2f1e9d61688 ;; \
      x86_64) sha256=6cd8e7a5f6acb7b23c5032d9b464f5c935d596d34759640fa5b42a76ea004f14 ;; \
      *) echo "Unsupported MinIO architecture" >&2; exit 1 ;; \
    esac; \
    version=RELEASE.2025-09-07T16-13-09Z; \
    curl -fsSL --retry 3 --retry-all-errors --connect-timeout 15 --max-time 120 -o /tmp/minio.apk \
      "https://github.com/minio/minio/releases/download/$version/minio_20250907161309.0.0_$arch.apk"; \
    echo "$sha256  /tmp/minio.apk" | sha256sum -c -; \
    apk add --no-network --no-scripts --allow-untrusted /tmp/minio.apk; \
    cp "$(command -v minio)" /minio

FROM scratch
COPY --from=download /minio /minio
ENTRYPOINT ["/minio"]
