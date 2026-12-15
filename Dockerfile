FROM python:3.12-slim

ARG VOTE_BUILD_ID
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VOTE_BUILD_ID=${VOTE_BUILD_ID}
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py database.py i18n.py translations.json schema.sql ./
COPY templates/ templates/
COPY public/static/ public/static/
USER 1000:1000
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--preload", "--control-socket", "/tmp/vote-gunicorn.ctl", "app:app"]
