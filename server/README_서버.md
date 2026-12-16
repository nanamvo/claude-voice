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
- Fly.io: 가입·결제 수단 등록은 지훈님이 직접. 그다음 저장소 맨 위에서 `powershell -ExecutionPolicy Bypass -File server\deploy_fly.ps1`
  (로그인 확인 → 앱·저장 공간 만들기 → 올리기 → 주소와 접속 열쇠를 지훈님 화면에만 보여 줌. 아무것도 설치하지 않음)
- 내 서버(VM, 예: Oracle 무료)에 올리기: 가입·VM 만들기는 지훈님이 직접. VM 에 Docker 와 git 을 OS 기본 꾸러미로 깔고
  (인터넷 스크립트를 바로 실행하지 말 것), 방화벽에서 80·443 을 열고, 이 저장소를 받은 뒤
  `cd server/vm && SITE=<공인IP를 -로 이은 것>.sslip.io docker compose up -d --build`
  (예: 공인 IP 1.2.3.4 → `SITE=1-2-3-4.sslip.io`). Caddy 가 https 인증서를 자동으로 받음.
  접속 열쇠는 `docker compose exec claude cat /data/token` 으로 지훈님 화면에서만 보기.
- 접속 열쇠 보기: 서버 안에서 `cat /data/token` (채팅이나 로그에 붙이지 말 것)
- 휴대폰 연결은 더 쉽게: 이미 연결된 기기의 설정 → 다른 기기 연결 → 번호 받기. 새 기기에서 그 6자리를 넣으면 끝
  (5분, 한 번만, 1분에 다섯 번 넘게 틀리면 잠깐 막힘)

## 앱을 닫아도 알림 받기 (웹 푸시)
- 웹 앱 설정에서 '앱을 닫아도 알림 받기'를 켜면, 알림·타이머가 울릴 때 휴대폰에 알림이 옵니다.
- 알림 내용은 그 기기만 풀 수 있게 암호화되어 브라우저 회사의 푸시 서버(구글·애플 등)를 거쳐 갑니다.
- 아이폰은 사파리 공유 버튼에서 '홈 화면에 추가'로 연 앱에서만 됩니다 (iOS 16.4 이상).
- 서버 서명 키는 data/vapid.pem 에 처음 한 번 만들어집니다. 저장소에 올리지 마세요 (.gitignore 에 있음).
