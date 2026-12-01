FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# tzdata so zoneinfo can resolve TIMEZONE on a slim image
RUN pip install --no-cache-dir -r requirements.txt tzdata
COPY bot.py messages.txt ./
ENV PYTHONUNBUFFERED=1
CMD ["python", "bot.py"]
