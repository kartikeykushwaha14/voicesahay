# One Dockerfile, two flavours (see docker-compose.yml):
#   light (default)  web app + demo mode + browser voice. Builds in about a minute, needs no GPU.
#   WITH_TTS=true    + PyTorch (CUDA 12.8) + OmniVoice, so the voice runs on the NVIDIA GPU.
FROM python:3.12-slim
ARG WITH_TTS=false
WORKDIR /app
COPY requirements.txt .

# Light install: everything ABOVE the "optional" line in requirements.txt
RUN sed '/optional: real OmniVoice/,$d' requirements.txt > base.txt && pip install --no-cache-dir -r base.txt

# Full install, in the order OmniVoice asks for:  1) PyTorch with CUDA   2) pip install omnivoice
RUN if [ "$WITH_TTS" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 && rm -rf /var/lib/apt/lists/* \
      && pip install --no-cache-dir torch==2.8.0+cu128 torchaudio==2.8.0+cu128 --extra-index-url https://download.pytorch.org/whl/cu128 \
      && pip install --no-cache-dir -r requirements.txt; \
    fi

COPY backend ./backend
COPY frontend ./frontend
RUN mkdir -p data
EXPOSE 3000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "3000"]
