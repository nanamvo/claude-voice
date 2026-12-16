# 클로드 서버 (어디서든 연결)

집 PC 가 꺼져 있어도 휴대폰·웹에서 대화·메모·알림이 되게 하는 '두뇌'입니다.

## 구조
- **서버(이 폴더)**: 받아쓰기(Deepgram), 대답 AI(Claude 키가 있으면 Claude, 없으면 Gemini), 목소리(프라이데이),
  대화 기억(2주), "기억해 둬" 메모, 알림·타이머. 모두 서버의 `/data` 에 저장.
- **웹 앱(PWA)**: 서버 주소로 들어가 휴대폰 홈 화면에 추가. 마이크를 누르고 말하면 말이 끝날 때 저절로 보냄.
  대답 뒤 6초 동안 다시 들어서 이어 말할 수 있음. 노치를 누르면 말 멈춤.
- **집 PC**: 설정 창 '어디서든' 탭에 서버 주소와 접속 열쇠를 넣으면 서버에 붙음.
  휴대폰에서 "유튜브 일시정지" 같은 PC 일을 시키면 PC 가 하고, 대답은 시킨 기기로 감. PC 가 꺼져 있으면 그렇다고 말함.

## 보안
- 접속은 서버가 처음 켤 때 만든 접속 열쇠(`/data/token`)로만. 틀리면 1초 늦게 거절.
- 키(Deepgram·Claude·Gemini)는 웹 앱 설정에서 붙여 넣으면 서버 `/data/.env` 에만 저장(본인만 읽기), 다시 보여 주지 않음.
- 반드시 https 뒤에 둠 (Fly.io 는 기본 https, 자체 서버면 Caddy 나 Cloudflare Tunnel 로).
- `/data` 와 `.env`, 서명 키는 저장소에 올리지 않음 (.gitignore).

## 띄우기
- 시험: `cd server && pip install -r requirements.txt && python hub.py` → http://localhost:8787
- Docker: 저장소 맨 위에서 `docker build -f server/Dockerfile -t claude-server .` 후
  `docker run -d -p 8787:8787 -v claude-data:/data claude-server`
- Fly.io: `fly launch --no-deploy -c server/fly.toml`, `fly volumes create claude_data -s 1 -r nrt`, `fly deploy -c server/fly.toml`
- 접속 열쇠 보기: 서버 안에서 `cat /data/token` (채팅이나 로그에 붙이지 말 것)
