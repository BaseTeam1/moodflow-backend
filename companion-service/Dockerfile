FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt constraints.txt ./
RUN pip install -r requirements.txt -c constraints.txt

COPY companion ./companion

RUN useradd --create-home --uid 1000 appuser
USER appuser

EXPOSE 8100

CMD ["uvicorn", "companion.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8100"]
