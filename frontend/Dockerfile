# Build from the frontend directory: docker build -f Dockerfile .
FROM node:24-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
# Rewrites are resolved at build time, so the API origin is a build argument.
ARG CODEPILOT_API_ORIGIN=http://api:8000
ENV CODEPILOT_API_ORIGIN=$CODEPILOT_API_ORIGIN NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:24-slim
WORKDIR /web
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build /web/.next/standalone ./
COPY --from=build /web/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
