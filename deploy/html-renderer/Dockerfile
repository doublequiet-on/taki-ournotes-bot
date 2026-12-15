# Browser and client must match. The pinned base is Linux amd64, Playwright 1.66.0.
FROM mcr.microsoft.com/playwright@sha256:53d5d5e3cd8179ce4918b00797931f5bc2c4ea4963349bef423e6d43628308e9
WORKDIR /opt/renderer
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund && npm cache clean --force
COPY server.cjs ./
USER pwuser
CMD ["node", "server.cjs"]
