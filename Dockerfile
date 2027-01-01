FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CREATOR_AUTH_REQUIRED=true FACEBOOK_DRY_RUN=true INSTAGRAM_DRY_RUN=true THREADS_DRY_RUN=true X_DRY_RUN=true FANVUE_DRY_RUN=true FAN_COMMENT_AUTO_REPLY=false MODEL_SUBMISSION_PUBLIC_ENABLED=false CREATOR_ARCHIVE_ROOT=/app/canon/archive CREATOR_STUDIO_ROOT=/app/canon/studio
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1000 creator && useradd --uid 1000 --gid 1000 --system --create-home creator
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt gunicorn==27.0.1
COPY --chown=creator:creator app.py ./
COPY --chown=creator:creator frikshun_creator/ frikshun_creator/
COPY --chown=creator:creator templates/ templates/
COPY --chown=creator:creator tests/ tests/
RUN mkdir -p /app/instance/uploads /app/canon/archive /app/canon/studio && chown -R creator:creator /app/instance
USER creator
EXPOSE 5050
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:5050/terms', timeout=3).status == 200"]
CMD ["python", "-m", "frikshun_creator.private_entrypoint"]
