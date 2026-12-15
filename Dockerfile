FROM ghcr.io/saladtechnologies/comfyui-api@sha256:36aa037f13b3cac57457bfbae9d3a019dfebebb811f49c5488775a442b3daef2
# The upstream manifest downloads a DreamShaper fp16 checkpoint before ComfyUI starts.
# Network transfer may occur while the instance is billable. Verify model license before use.
COPY manifest.yml /opt/gpu-studio/manifest.yml
ENV MANIFEST=/opt/gpu-studio/manifest.yml
