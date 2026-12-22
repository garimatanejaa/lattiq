FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE=/opt/models
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
# the Dart grammar ships as source, so a compiler is needed while installing
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates gcc libc6-dev \
 && pip install --no-cache-dir . \
 && apt-get purge -y --auto-remove gcc libc6-dev && rm -rf /var/lib/apt/lists/* \
 && python -c "from lattiq.index.embed import FastEmbedder; FastEmbedder()" \
 && useradd --create-home lattiq && mkdir /state && chown -R lattiq /state /opt/models
USER lattiq
ENTRYPOINT ["lattiq"]
CMD ["serve"]
