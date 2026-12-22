FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE=/opt/models
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . \
 && python -c "from starchart.index.embed import FastEmbedder; FastEmbedder()" \
 && useradd --create-home starchart && mkdir /state && chown -R starchart /state /opt/models
USER starchart
ENTRYPOINT ["starchart"]
CMD ["serve"]
