FROM python:3.13-alpine
COPY rotator.py /app/rotator.py
USER nobody
CMD ["python", "/app/rotator.py"]
