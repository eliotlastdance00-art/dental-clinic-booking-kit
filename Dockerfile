# The whole kit in one image: website, chat, admin panel, bot. Start it with compose.yaml.
# Everything that has to survive is in /data and /backups; the rest of the container can be thrown away.
FROM node:24-slim AS node

FROM python:3.13-slim
# the website is built again whenever the doctor saves something; that needs only the node program itself
COPY --from=node /usr/local/bin/node /usr/local/bin/node

LABEL org.opencontainers.image.source=https://github.com/eliotlastdance00-art/dental-clinic-booking-kit
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

# a fixed number, so a folder on the server can be given to this user (see BACKUP_DIR in the README)
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin kit \
 && install -d -o kit -g kit -m 700 /data /backups

COPY bot ./bot
COPY config ./config
COPY locales ./locales
COPY presets ./presets
COPY scripts/prerender.mjs ./scripts/
COPY site ./site
RUN python -m compileall -q bot

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data DB_PATH=/data/clinic.db BACKUP_DIR=/backups WEB_HOST=0.0.0.0 WEB_PORT=8080
USER kit
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --start-interval=2s CMD ["python", "-m", "bot.alive"]
CMD ["python", "-m", "bot"]
