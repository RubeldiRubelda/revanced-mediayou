FROM python:3.12-slim
WORKDIR /app
COPY panel.py .
USER 65534:65534
CMD ["python", "-u", "panel.py"]
