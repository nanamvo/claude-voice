# 클로드 서버. 빌드는 저장소 맨 위에서:  docker build -f server/Dockerfile -t claude-server .
FROM python:3.12-slim
ENV TZ=Asia/Seoul PYTHONUNBUFFERED=1 CLAUDE_VOICE_DATA=/data PORT=8787
WORKDIR /srv
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY app/ app/
COPY server/ server/
RUN rm -rf server/data && useradd -m claude && mkdir -p /data && chown claude /data
USER claude
VOLUME ["/data"]
EXPOSE 8787
CMD ["python", "server/hub.py"]
