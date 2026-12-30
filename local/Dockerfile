# syntax=docker/dockerfile:1
# The local run's image (design D13, section 7): the app's production image exactly as
# python/Dockerfile builds it, plus the three things the local run adds to it. local/compose.yaml
# builds that image first and hands it over as the build context named `api`, so nothing of the
# template's Dockerfile is copied here and a template update reaches this image by itself.
# The build context is the checkout, cut down to web/dist by Dockerfile.dockerignore.
ARG API_IMAGE=api
FROM ${API_IMAGE}
# The snapshot store's default place in the image (../data/snapshots from /app), owned by the
# app's user: a new named volume mounted here starts with that owner, so the non-root app can write.
USER 0:0
# ssh, and the nc that takes it through the egress proxy: the `system` service's (D21), which runs
# this image as the others do. A client alone: nothing here listens.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends openssh-client netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*
RUN install --directory --owner 10001 --group 10001 /data/snapshots
USER 10001:10001
# The built web app (`make web-build`), served by the app from its own origin (web.py).
COPY web/dist /srv/web
ENV APP_MISSION_CONTROL_WEB_DIR=/srv/web
