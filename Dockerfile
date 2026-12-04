FROM python:3.12-slim
WORKDIR /app
COPY app.py .
ENV PYTHONUNBUFFERED=1
CMD ["python", "-u", "/app/app.py"]
