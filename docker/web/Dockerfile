# syntax=docker/dockerfile:1
FROM node:26-slim AS build

# Next는 기본으로 사용 통계를 Vercel에 보낸다. 끈다
ENV NEXT_TELEMETRY_DISABLED=1 \
    CI=1

WORKDIR /app

# Node 26에는 corepack이 없다. pnpm은 package.json의 packageManager에 적힌 버전을 npm으로 설치한다
COPY package.json pnpm-lock.yaml ./
RUN npm install -g "$(node -p "require('./package.json').packageManager")"

# 의존성 레이어를 소스보다 먼저 둔다: 소스만 바뀌면 이 레이어는 캐시에서 온다
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile

COPY . .
RUN pnpm build


FROM node:26-slim

# HOSTNAME: Next의 서버는 이 주소에 붙는다. Docker가 컨테이너 ID를 넣어 두므로 그대로 두면
# 컨테이너 안의 127.0.0.1(헬스체크)로는 붙지 않는다
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

WORKDIR /app

# standalone 출력에는 서버(server.js)와 필요한 의존성만 있다. 정적 파일은 따로 넣어야 한다.
# node 사용자(uid 1000)는 기본 이미지에 있다
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static

USER node

EXPOSE 3000

CMD ["node", "server.js"]
