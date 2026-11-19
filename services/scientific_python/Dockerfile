ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
RUN pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 networkx==3.4.2 pandas==2.2.3
COPY worker.py /opt/ogas/worker.py
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 HOME=/workspace
WORKDIR /workspace
USER 65534:65534
ENTRYPOINT ["timeout", "--signal=KILL", "30s", "python", "-I", "/opt/ogas/worker.py"]
