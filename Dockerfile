# Not built or run yet: written for the deployment discussion, to be tested before it is relied on.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 PORT=8080 FUND_NAV_DOCS=0
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py ./
COPY src ./src
COPY samples ./samples

# run as an unprivileged user; nothing is written to disk by the service
RUN useradd --system --no-create-home navuser
USER navuser

EXPOSE 8080
CMD ["python", "app.py"]
