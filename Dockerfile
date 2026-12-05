# One image: build the React front end, then serve it and the API from Python.
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 TZ=Asia/Kolkata \
    NSE_TS_HOST=0.0.0.0 NSE_TS_DATA_DIR=/app/data
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY run.py ./
COPY backend/ backend/
COPY --from=ui /ui/dist frontend/dist
# Render sets $PORT; run.py reads it.
CMD ["python", "run.py"]
