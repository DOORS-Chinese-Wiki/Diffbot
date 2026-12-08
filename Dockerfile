FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Singapore \
    DIFFBOT_ROOT=/opt/diffbot \
    DIFFBOT_CONFIG=/opt/diffbot/config/diffbot.yaml \
    DIFFBOT_DATA_DIR=/opt/diffbot/data \
    QQ_OFFICIAL_DATA=/var/lib/diffbot-qq-official \
    PYTHONPATH=/opt/diffbot:/opt/diffbot/qq_official

WORKDIR /opt/diffbot

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --gid 10001 diffbot \
    && useradd --uid 10001 --gid diffbot --home-dir /opt/diffbot --shell /usr/sbin/nologin diffbot \
    && mkdir -p /opt/diffbot/data /opt/diffbot/config /var/lib/diffbot-qq-official \
    && chown -R diffbot:diffbot /opt/diffbot /var/lib/diffbot-qq-official

COPY --chown=diffbot:diffbot . .

USER diffbot

HEALTHCHECK --interval=60s --timeout=10s --start-period=180s --retries=3 \
    CMD ["python", "-m", "diffbot_core.healthcheck"]

CMD ["python", "main.py"]
