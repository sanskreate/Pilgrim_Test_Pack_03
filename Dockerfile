FROM python:3.11-slim
RUN useradd -m -u 1000 app
WORKDIR /srv/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# Load the OCR models once now, so a cold start never depends on a download.
RUN python -c "from rapidocr import RapidOCR; RapidOCR()"
COPY backend/app ./app
COPY data /srv/data
RUN chown app /srv/backend
USER app
ENV PORT=7860
EXPOSE 7860
# One process: the background worker runs inside it.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers"]
