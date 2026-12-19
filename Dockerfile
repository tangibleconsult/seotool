FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data HOST=0.0.0.0 PORT=8765
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Reading JavaScript-built sites: build with --build-arg JS_RENDER=1 (adds about 400 MB)
ARG JS_RENDER=0
RUN if [ "$JS_RENDER" = "1" ]; then pip install --no-cache-dir playwright && playwright install --with-deps chromium; fi
COPY . .
RUN mkdir -p /data
EXPOSE 8765
CMD ["python", "app.py"]
