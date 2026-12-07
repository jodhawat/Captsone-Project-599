FROM python:3.12-slim
WORKDIR /app
RUN useradd -u 1000 -m app && mkdir -p /app/data && chown app /app/data
COPY surgeon ./surgeon
COPY evals ./evals
COPY examples ./examples
USER app
ENV SURGEON_HOST=0.0.0.0 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "surgeon", "serve"]
