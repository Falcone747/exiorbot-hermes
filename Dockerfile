FROM nousresearch/hermes-agent:v0.23.4

USER root

# huggingface_hub for memory sync to a private dataset (ephemeral disks).
# The image ships uv under /opt/hermes/tools but not on PATH, and the venv has no pip.
RUN set -eux; \
    UV="$(find /opt/hermes/tools -name uv -type f | head -n1)"; \
    test -n "$UV"; \
    "$UV" pip install --python /opt/hermes/.venv/bin/python3 --no-cache "huggingface_hub>=0.26"

COPY seed /opt/exior/seed
COPY scripts /opt/exior/scripts
RUN chmod 755 /opt/exior/scripts/*.sh /opt/exior/scripts/*.py \
    && chmod 644 /opt/exior/seed/SOUL.md /opt/exior/seed/config.yaml

EXPOSE 8080 10000 7860

# Stay PID 1 so s6-overlay supervises the gateway and dashboard.
ENTRYPOINT ["/opt/exior/scripts/wrapper.sh"]
