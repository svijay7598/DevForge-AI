# syntax=docker/dockerfile:1
# ---------------------------------------------------------------------------
# Build. Node 24.15+ is a hard Angular 22 requirement — the CLI refuses to
# run on anything older, so the tag is pinned rather than floating on :24.
# ---------------------------------------------------------------------------
FROM node:24.15-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
RUN npm run build

# ---------------------------------------------------------------------------
# Serve
# ---------------------------------------------------------------------------
FROM nginx:alpine AS runtime

COPY --from=build /app/dist/devforge-web/browser /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

# 127.0.0.1, not localhost: busybox wget resolves localhost to ::1 first and
# the healthcheck then fails even though the server is fine.
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null 2>&1 || exit 1
