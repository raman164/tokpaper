FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /build
COPY pyproject.toml LICENSE README.md ./
COPY tokpaper ./tokpaper
RUN pip install --no-cache-dir . && cd / && rm -rf /build

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin tokpaper \
    && mkdir /config && chown 10001 /config
USER 10001
WORKDIR /config

EXPOSE 8098/tcp 48090/udp
VOLUME /config

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8098/health', timeout=4).status == 200 else 1)"]

CMD ["tokpaper","serve","--config","/config/tokpaper.toml","--port","8098"]
