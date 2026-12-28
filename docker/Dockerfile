FROM python:3.15-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY source/pyproject.toml ./
COPY source/src ./src
RUN pip install --no-cache-dir .

WORKDIR /work
ENTRYPOINT ["configs-render"]
CMD ["/work/render.json"]
