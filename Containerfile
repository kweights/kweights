# kweights container image: the web UI is built with Node.js, then served by the Python backend.
#   podman build -t kweights:dev -f Containerfile .
# Base images are pinned by digest; update them with their security rebuilds.

# ---- 1. web UI -------------------------------------------------------------------------
# ubi9/nodejs-22, built 2026-12-02
FROM registry.access.redhat.com/ubi9/nodejs-22@sha256:34fd500ecdf97c05416d23f85089e7b3ba55c6468ab3c97f54262a458c675524 AS frontend
WORKDIR /opt/app-root/src/frontend
COPY --chown=1001:0 frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY --chown=1001:0 brand/ /opt/app-root/src/brand/
COPY --chown=1001:0 frontend/ ./
RUN npm run build

# ---- 2. runtime ------------------------------------------------------------------------
# ubi9/python-312, built 2026-12-02
FROM registry.access.redhat.com/ubi9/python-312@sha256:fe8ca882d4a0168b1761ce4baaccd85c800eaffef63f9a130d0d4a74ea26424a

ARG VERSION=dev
LABEL org.opencontainers.image.title="kweights" \
      org.opencontainers.image.description="Load Hugging Face models into OpenShift AI, verified and ready to serve." \
      org.opencontainers.image.source="https://github.com/kweights/kweights" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}" \
      name="kweights" \
      summary="Load Hugging Face models into OpenShift AI, verified and ready to serve." \
      io.k8s.display-name="kweights" \
      io.openshift.tags="ai,models,huggingface,s3"

WORKDIR /opt/app-root/src
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/kweights ./kweights
COPY --from=frontend /opt/app-root/src/frontend/dist ./kweights/static
COPY LICENSE ./

USER 0
# Precompile, so a read-only root file system works; group 0 may read (OpenShift runs with a random UID in group 0).
RUN python -m compileall -q kweights && chown -R 1001:0 /opt/app-root/src && chmod -R g=u /opt/app-root/src \
    && mkdir -p /data && chown 1001:0 /data && chmod 0775 /data
USER 1001

ENV DATA_DIR=/data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    METRICS_PORT=9090

VOLUME /data
EXPOSE 8080 9090
CMD ["python", "-m", "kweights"]
