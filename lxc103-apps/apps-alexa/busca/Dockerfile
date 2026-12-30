FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends adb && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py music.py tv.py video.py servidor.py .
EXPOSE 5001
CMD ["python", "-u", "app.py"]
