FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY config config
COPY src src
RUN pip install --no-cache-dir -e .
ENTRYPOINT ["lgc", "mcp", "--db", "/data/books.sqlite"]
