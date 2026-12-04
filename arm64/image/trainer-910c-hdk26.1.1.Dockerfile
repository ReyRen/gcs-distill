ARG BASE_IMAGE=172.18.127.43:80/sft-images/llama-factory-ascend910c-gcs:0.9.3-cann9.1.1-py312-torch2.10.0-npu2.10.0.post6-hdk26.1.1-arm64
FROM ${BASE_IMAGE}

ARG BASE_IMAGE=172.18.127.43:80/sft-images/llama-factory-ascend910c-gcs:0.9.3-cann9.1.1-py312-torch2.10.0-npu2.10.0.post6-hdk26.1.1-arm64
ARG REVISION=ca75f1edf3cb50343ed1c98605141c3e22075b5f
ENV PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 WANDB_DISABLED=true \
    PIP_NO_INDEX=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 TOKENIZERS_PARALLELISM=false

WORKDIR /opt/llamafactory
COPY requirements.lock /opt/llamafactory/gcs-requirements.lock
RUN --mount=type=bind,source=wheels,target=/wheels \
    python3 -m pip install --no-index --no-deps --no-compile --find-links=/wheels -r /opt/llamafactory/gcs-requirements.lock \
    && python3 -m pip freeze > /opt/llamafactory/runtime-requirements.lock
COPY --chmod=0755 ascend-train.py /usr/local/bin/gcs-ascend-train

LABEL org.opencontainers.image.title="GCS Distill ARM64 Ascend 910C student trainer" \
      org.opencontainers.image.version="0.9.3-cann9.1.1-torch2.10.0-hdk26.1.1-910c-vl-arm64" \
      org.opencontainers.image.source="https://github.com/hiyouga/LLaMA-Factory" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.base.name="${BASE_IMAGE}" \
      gcs.application="gcs-distill" gcs.role="student-trainer" \
      gcs.ascend.hdk="26.1.1" gcs.ascend.product="910C" gcs.cann.version="9.1.1" gcs.torch_npu.version="2.10.0.post6"
ENTRYPOINT []
CMD ["llamafactory-cli", "version"]
