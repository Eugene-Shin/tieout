FROM node:22-slim AS build
WORKDIR /src
RUN npm install --global pnpm@10.28.0
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN NEXT_TELEMETRY_DISABLED=1 pnpm build

FROM node:22-slim
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build /src/.next/standalone /app
USER node
CMD ["node", "/app/server.js"]
