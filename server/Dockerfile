FROM python:3.12-slim
# ffmpeg: length + corruption checks. libchromaprint-tools: fpcalc for the optional AcoustID check.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY crate_server ./crate_server
RUN pip install --no-cache-dir .
EXPOSE 8689
CMD ["crate-server"]
