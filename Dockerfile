FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 EXPORT_DIR=/data/exports HISTORY_DIR=/data/history
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY . .
# start.py writes /data/app.env
RUN SECRET_KEY=build python manage.py collectstatic --noinput -v 0 \
 && python -m compileall -q . \
 && ln -s /data/app.env .env \
 && useradd --uid 10001 --home-dir /data --shell /usr/sbin/nologin app \
 && install -d -m 700 -o app -g app /data
USER app
VOLUME /data
EXPOSE 8000
CMD ["python", "deploy/docker/start.py"]
