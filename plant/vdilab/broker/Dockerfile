FROM python:3.13-alpine
RUN pip install --no-cache-dir "psycopg[binary]==3.2.10"
COPY broker.py /broker.py
USER nobody
CMD ["python", "-u", "/broker.py"]
