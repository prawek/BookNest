FROM node:22-alpine AS frontend-build
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS native
RUN apt-get update && apt-get install -y --no-install-recommends g++ libgomp1 ca-certificates
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.6.0
COPY backend/voice.cpp /src/voice.cpp
RUN T=/usr/local/lib/python3.12/site-packages/torch && \
    ABI=$(python -c 'import torch; print(int(torch._C._GLIBCXX_USE_CXX11_ABI))') && \
    mkdir -p /opt/voice/lib && \
    g++ -std=c++17 -O0 -g0 -D_GLIBCXX_USE_CXX11_ABI=$ABI -I$T/include -I$T/include/torch/csrc/api/include \
    /src/voice.cpp -L$T/lib -Wl,--no-as-needed -ltorch -ltorch_cpu -lc10 -Wl,-rpath,/opt/voice/lib -o /opt/voice/run && \
    cp $T/lib/libtorch.so $T/lib/libtorch_cpu.so $T/lib/libc10.so /opt/voice/lib/ && \
    find $T/lib -name 'libgomp*.so*' -exec cp {} /opt/voice/lib/ \;

COPY backend/app/silero.py /app/backend/app/silero.py
WORKDIR /app
RUN pip install --no-cache-dir "numpy<3" && python -m backend.app.silero install

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 MALLOC_ARENA_MAX=2
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu ca-certificates libgomp1 && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY --from=native /opt/voice /opt/voice
ENV BOOKNEST_RUNNER=/opt/voice/run LD_LIBRARY_PATH=/opt/voice/lib
COPY --from=native /app/voices /app/voices
COPY backend/ /app/backend/
RUN python -m backend.app.speech_engine
COPY --from=frontend-build /app/frontend/dist /app/frontend/dist
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn backend.app.main:app --workers 1 --host 0.0.0.0 --port ${PORT:-10000}"]
