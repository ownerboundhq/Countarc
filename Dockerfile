FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt requirements-agent.txt ./
RUN pip install --no-cache-dir -r requirements-agent.txt && useradd --create-home --uid 10001 countarc && install -d -m 700 -o countarc -g countarc /data
COPY *.py ./
USER countarc
ENV PYTHONUNBUFFERED=1 COUNTARC_DEMO_BIND=0.0.0.0
EXPOSE 8081
CMD ["python","demo.py"]
