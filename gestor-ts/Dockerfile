# El contexto de build es la raíz del repositorio: docker build -f gestor-ts/Dockerfile .
FROM node:22-alpine AS compilacion
WORKDIR /app
COPY gestor-ts/package.json gestor-ts/package-lock.json ./
RUN npm ci
COPY gestor-ts/tsconfig.json ./
COPY gestor-ts/src ./src
RUN npm run build

FROM node:22-alpine AS ejecucion
ENV NODE_ENV=production \
    ESQUEMA_SQL=/app/sql/001_esquema.sql
WORKDIR /app
COPY gestor-ts/package.json gestor-ts/package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force
COPY --from=compilacion /app/dist ./dist
COPY backend/sql/001_esquema.sql ./sql/001_esquema.sql
USER node
EXPOSE 8001
CMD ["node", "dist/servidor.js"]
