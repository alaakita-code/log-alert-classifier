FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY config ./config
COPY src ./src
COPY dashboard.py .
ENV PYTHONPATH=/app/src LAC_DB=/data/lac.db
VOLUME /data
EXPOSE 8000 8501
CMD ["uvicorn", "lac.api:app", "--host", "0.0.0.0", "--port", "8000"]
