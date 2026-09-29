FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY voice_base ./voice_base
# The model is downloaded on first start into this volume, not baked into the image.
ENV HF_HOME=/models
# "voice" is already a Debian system group, so the user has its own name.
RUN useradd --uid 1001 --create-home voicebase
# Docker copies this ownership into an empty named volume mounted here, so the model can download.
RUN mkdir /models && chown voicebase:voicebase /models
USER voicebase
EXPOSE 7840
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7840/health')"
CMD ["python", "-m", "voice_base"]
