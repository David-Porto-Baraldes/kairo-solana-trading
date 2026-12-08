FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY kairo_q ./kairo_q
COPY LICENSE ./

EXPOSE 8080
CMD ["sh", "-c", "uvicorn kairo_q.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
