FROM nousresearch/hermes-agent:v0.23.4

USER root

# huggingface_hub for memory sync to a private dataset (free Spaces have ephemeral disks)
RUN set -eux; \
    if command -v uv >/dev/null 2>&1; then \
      uv pip install --system --no-cache "huggingface_hub>=0.26"; \
    elif command -v pip3 >/dev/null 2>&1; then \
      pip3 install --no-cache-dir "huggingface_hub>=0.26"; \
    else \
      python3 -m pip install --no-cache-dir "huggingface_hub>=0.26"; \
    fi

COPY seed /opt/exior/seed
COPY scripts /opt/exior/scripts
RUN chmod 755 /opt/exior/scripts/*.sh /opt/exior/scripts/*.py \
    && chmod 644 /opt/exior/seed/SOUL.md /opt/exior/seed/config.yaml

EXPOSE 10000 7860

# Stay PID 1 so s6-overlay supervises the gateway and dashboard.
ENTRYPOINT ["/opt/exior/scripts/wrapper.sh"]
