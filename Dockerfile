FROM ghcr.io/saladtechnologies/comfyui-api@sha256:36aa037f13b3cac57457bfbae9d3a019dfebebb811f49c5488775a442b3daef2
COPY manifest.yml /opt/gpu-studio/manifest.yml
COPY gateway/proxy.py /opt/gpu-studio/proxy.py
COPY gateway/start.sh /opt/gpu-studio/start.sh
RUN sed -i 's/\r$//' /opt/gpu-studio/start.sh && chmod 755 /opt/gpu-studio/start.sh && python -c 'import aiohttp'
ENV MANIFEST=/opt/gpu-studio/manifest.yml
CMD ["/opt/gpu-studio/start.sh"]
