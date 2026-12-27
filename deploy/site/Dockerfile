# The site: its pages and the web server. Built from the root of the repository, whose files the pages read:
#   docker build -f deploy/site/Dockerfile .
FROM oven/bun:1.5.0-alpine@sha256:7e147893b5d516a55e86dddb9e2613c9ff255533f43d88ae870f5fc86e897645 AS build
WORKDIR /kiseki/site
COPY site/package.json site/bun.lock ./
RUN bun install --frozen-lockfile
COPY rocknix/dm_version.py /kiseki/rocknix/
COPY deploy/rocknix/targets.json deploy/rocknix/sources.json /kiseki/deploy/rocknix/
COPY site ./
RUN bun run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03
COPY deploy/site/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /kiseki/site/dist /srv/www
# Without the image's entrypoint scripts, which rewrite /etc/nginx.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
