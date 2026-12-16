# 클로드 서버 (어디서든 연결)

집 PC 가 꺼져 있어도 휴대폰·웹에서 대화·메모·알림이 되게 하는 '두뇌'입니다.

## 구조
- **서버(이 폴더)**: 받아쓰기(Deepgram), 대답 AI(Claude 키가 있으면 Claude, 없으면 Gemini), 목소리(프라이데이),
  대화 기억(2주), "기억해 둬" 메모, 알림·타이머. 모두 서버의 `/data` 에 저장.
- **웹 앱(PWA)**: 서버 주소로 들어가 휴대폰 홈 화면에 추가. 마이크를 누르고 말하면 말이 끝날 때 저절로 보냄.
  대답 뒤 6초 동안 다시 들어서 이어 말할 수 있음. 노치를 누르면 말 멈춤.
- **집 PC**: 설정 창 '어디서든' 탭에 서버 주소와 연결 번호 6자리를 넣고 '연결'을 누르면 1분 안에 서버에 붙음
  (긴 접속 열쇠는 PC 의 .env 에만 저장되고 화면에 안 보임). "PC에서 유튜브 켜 줘"처럼 말해도 PC 는 'PC에서'를 빼고 들음.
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
- Fly.io (가장 쉬운 길): 가입·결제 수단 등록과 flyctl 설치는 지훈님이 직접. 그다음 비서 설정 창 '어디서든' > '서버 올리기'
  (= 프로그램 폴더 installer\서버_올리기.bat). 로그인 확인 → 앱·저장 공간 만들기 → Fly.io 빌더로 올리기(이 PC 에 Docker 필요 없음)
  → 이 PC 를 번호로 연결 → 휴대폰에 넣을 주소와 6자리 번호를 보여 줌. 아무것도 설치하지 않고, 접속 열쇠를 화면에 꺼내지 않음.
  서버 안에서 번호만 따로 받기: `fly ssh console -C "env CLAUDE_VOICE_DATA=/data python /srv/server/hub.py --new-code"` (15분, 한 번만)
- 저장소에서 직접: `powershell -ExecutionPolicy Bypass -File server\deploy_fly.ps1` (예전 방식)
- 내 서버(VM, 예: Oracle 무료)에 올리기: 가입·VM 만들기는 지훈님이 직접. VM 에 Docker 와 git 을 OS 기본 꾸러미로 깔고
  (인터넷 스크립트를 바로 실행하지 말 것), 방화벽에서 80·443 을 열고, 이 저장소를 받은 뒤
  `cd server/vm && SITE=<공인IP를 -로 이은 것>.sslip.io docker compose up -d --build`
  (예: 공인 IP 1.2.3.4 → `SITE=1-2-3-4.sslip.io`). Caddy 가 https 인증서를 자동으로 받음.
  접속 열쇠는 `docker compose exec claude cat /data/token` 으로 지훈님 화면에서만 보기.
- 접속 열쇠 보기: 서버 안에서 `cat /data/token` (채팅이나 로그에 붙이지 말 것)
- 휴대폰 연결은 더 쉽게: 이미 연결된 기기의 설정 → 다른 기기 연결 → 번호 받기. 새 기기에서 그 6자리를 넣으면 끝
  (5분, 한 번만, 1분에 다섯 번 넘게 틀리면 잠깐 막힘)

## 집 PC 스스로 점검
- 비서는 켜고 20초 뒤 켜짐·노치·비서 일꾼·마이크·받아쓰기(Deepgram) 연결을 점검해 `%LOCALAPPDATA%\ClaudeVoice\health.json`·`health_log.txt` 에 적음.
  적는 것은 버전, 통과 여부, 짧은 오류 요약뿐 (대화·목소리·화면 내용, 키 값은 안 적음). 서버에 붙어 있으면 서버 '연결 점검'에도 보임.
- 새 버전으로 바꾼 직후 노치나 비서 일꾼이 실패하면 시작기가 이전 버전으로 되돌림 (마이크·인터넷 문제는 기록만).

## 휴대폰 'PC 전원' 화면 (/power)
- 서버주소/power 를 열고 '홈 화면에 추가'하면 위젯처럼 한 번에 열려요 (아이콘은 빛 실 로고).
- 연결된 기기만 동작해요(6자리 번호로 연결). 끄기·재시작·절전은 한 번 더 확인하고, PC는 30초 뒤에 꺼지며 그 전에 '끄기 취소'로 멈출 수 있어요. PC에서도 소리로 알려요.
- 켜기: 꺼진 PC에는 비서가 없어서 서버가 직접 못 켜요. 집 공유기(ipTIME)의 원격 켜기(WOL)를 써요. 공유기 비밀번호는 서버에 두지 않아요.
  1. PC 설정 '어디서든' 탭 → '원격 켜기 준비' (랜카드 매직 패킷 깨우기 켜기, 빠른 시작 끄기, 관리자 확인 필요)
  2. 바이오스: Advanced → APM Configuration → ErP Ready Disabled, Power On By PCI-E Enabled
  3. ipTIME 관리 페이지 → 고급 설정 → 특수기능 → WOL 기능에 PC 등록
  4. 밖에서 켜려면 ipTIME 공식 'ipTIME WOL' 앱 + 공유기 원격 관리 포트(관리 비밀번호를 길게, 기본 포트 대신 다른 번호)
- 부탁하기 칸·빠른 버튼(음소거·소리 줄이기·유튜브 멈춤·모니터 끄기)은 집 PC 비서에게 글로 시켜요.

## 앱을 닫아도 알림 받기 (웹 푸시)
- 웹 앱 설정에서 '앱을 닫아도 알림 받기'를 켜면, 알림·타이머가 울릴 때 휴대폰에 알림이 옵니다.
- 알림 내용은 그 기기만 풀 수 있게 암호화되어 브라우저 회사의 푸시 서버(구글·애플 등)를 거쳐 갑니다.
- 아이폰은 사파리 공유 버튼에서 '홈 화면에 추가'로 연 앱에서만 됩니다 (iOS 16.4 이상).
- 서버 서명 키는 data/vapid.pem 에 처음 한 번 만들어집니다. 저장소에 올리지 마세요 (.gitignore 에 있음).


## Oracle 무료 서버에 올리기 (설정 창 버튼으로)

1. 설정 '어디서든' 탭 → '서버 처음 올리기 (Oracle 무료)' → **준비 글 복사**.
   글 안에는 비밀번호·API 키가 없고, 한 번용 PC 연결 번호의 해시만 있어요 (번호는 PC 의 .env 에만).
2. Oracle 에서 서버 만들기: 홈 지역은 Japan East (Tokyo, ap-tokyo-1) — 가입 목록에 서울·춘천이 없어서
   (2026-12-16 지훈님 화면). Ubuntu 24.04, 'Always Free' 표시가 있는 모양 중 Ampere A1 (1 OCPU·6GB) 먼저.
   "Out of capacity / 용량 부족"이 나오면 기다리지 말고 AMD VM.Standard.E2.1.Micro (1GB) 로 바꿔 만들기
   (준비 글이 2GB 스왑을 켜서 1GB 서버에서도 돌아감; 서버 이미지는 ARM·AMD 둘 다 됨).
   고급 옵션의 cloud-init 칸에 붙여 넣기. 서버의 공인 IP 를 적어 두기.
3. 서버가 속한 VCN 보안 목록에 TCP 80·443 들어오는 길 열기.
4. 설정 창에 공인 IP 를 넣고 **Oracle 서버 연결** → 켜질 때까지 기다렸다 PC 를 붙이고 휴대폰 6자리 번호를 보여 줌.

서버 안에서는 `vm/oracle_install.py` 가 manifest 서명·zip 지문을 확인한 버전만 깔고, 하루 한 번 새 서명 버전이
있으면 올리고, 안 켜지면 바로 전 버전으로 되돌려요. 데이터는 /opt/claude/data, 기록은 /var/log/claude-*.log.
주소는 공인 IP 를 이은 sslip.io 이름이고 https 인증서는 Caddy 가 받아요.
