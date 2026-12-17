ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
WORKDIR /project
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir 'torch==2.6.0+cpu' --index-url https://download.pytorch.org/whl/cpu \
 && python -m pip install --no-cache-dir -r requirements.txt
COPY app.py modeling.py pipeline.py ./
COPY frontend/ ./frontend/
ENV BP_OUTPUT=/data PYTHONDONTWRITEBYTECODE=1
EXPOSE 8787
ENTRYPOINT ["python", "app.py", "--host", "0.0.0.0", "--port", "8787"]
