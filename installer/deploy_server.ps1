# 클로드 서버를 Fly.io(도쿄)에 처음 올리고, 이 PC 를 붙이고, 휴대폰에 넣을 번호를 보여 줍니다.
# 지훈님이 Fly.io 가입·결제 수단 등록·flyctl 설치를 마친 뒤, 직접 실행할 때만 씀 (설정 창 '서버 올리기' 버튼 또는 서버_올리기.bat).
# 이 스크립트는 아무것도 설치하지 않고, 접속 열쇠를 화면이나 파일 로그에 꺼내지 않습니다 (번호로만 연결).
param([string]$App = "", [string]$Region = "nrt")
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$prog = Split-Path -Parent $here
$base = Split-Path -Parent $prog

function Say($t, $c = "Gray") { Write-Host $t -ForegroundColor $c }
function Stop-Here($t) { Say $t "Red"; Read-Host "엔터를 누르면 닫혀요"; exit 1 }

# 1) flyctl 찾기 (없으면 설치 안내만)
$fly = Get-Command fly -ErrorAction SilentlyContinue
if (-not $fly) { $fly = Get-Command flyctl -ErrorAction SilentlyContinue }
if (-not $fly) {
    $cand = Join-Path $env:USERPROFILE ".fly\bin\flyctl.exe"
    if (Test-Path $cand) { $fly = Get-Item $cand }
}
if (-not $fly) {
    Say "Fly.io 프로그램(flyctl)이 아직 없어요. 설치 안내 페이지를 열게요. 설치를 마치고 이 창을 다시 열어 주세요." "Yellow"
    Start-Process "https://fly.io/docs/flyctl/install/"
    Stop-Here "flyctl 설치가 먼저예요."
}
$fly = if ($fly.Source) { $fly.Source } else { $fly.FullName }

# 2) 서버 코드 위치 (설치된 PC: installer\server, 저장소: server)
$srv = Join-Path $here "server"
if (-not (Test-Path (Join-Path $srv "hub.py"))) { $srv = Join-Path $prog "server" }
if (-not (Test-Path (Join-Path $srv "hub.py"))) { Stop-Here "서버 파일을 찾지 못했어요. 비서를 업데이트한 뒤 다시 해 주세요." }
$appdir = Join-Path $prog "app"

# 3) 로그인 (브라우저에서 지훈님이 직접)
Say "1/5 Fly.io 로그인 확인" "Cyan"
& $fly auth whoami 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Say "브라우저에 Fly.io 로그인 창이 열려요. 직접 로그인해 주세요."
    & $fly auth login
    if ($LASTEXITCODE -ne 0) { Stop-Here "로그인이 안 됐어요." }
}

# 4) 앱 이름 (전에 만든 게 있으면 그대로, 없으면 새로)
$saved = Join-Path $base "fly_app.txt"
if (-not $App -and (Test-Path $saved)) { $App = (Get-Content $saved -Raw).Trim() }
Say "2/5 서버 자리 만들기" "Cyan"
$made = $false
if ($App) {
    & $fly status --app $App 2>$null | Out-Null
    $made = ($LASTEXITCODE -eq 0)
}
if (-not $made) {
    $names = @()
    if ($App) { $names += $App }
    $names += "claude-voice-jihun"
    1..3 | ForEach-Object { $names += ("claude-voice-" + (-join ((97..122) | Get-Random -Count 5 | ForEach-Object { [char]$_ }))) }
    foreach ($n in $names) {
        & $fly apps create $n 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $App = $n; $made = $true; break }
    }
    if (-not $made) { Stop-Here "서버 이름을 만들지 못했어요. 위 오류를 보여 주세요." }
}
Set-Content -Path $saved -Value $App -Encoding UTF8
Say "   서버 이름: $App"

$vols = & $fly volumes list --app $App --json | ConvertFrom-Json
if (-not ($vols | Where-Object { $_.name -eq "claude_data" })) {
    Say "   대화·메모·키를 둘 저장 공간(1GB)을 도쿄에 만들어요."
    & $fly volumes create claude_data --size 1 --region $Region --app $App --yes
    if ($LASTEXITCODE -ne 0) { Stop-Here "저장 공간을 만들지 못했어요." }
}

# 5) 올릴 묶음을 임시 폴더에 만들고 Fly.io 빌더로 올리기 (이 PC 에 Docker 필요 없음)
Say "3/5 서버 올리기 (몇 분 걸려요)" "Cyan"
$tmp = Join-Path $env:TEMP ("claude-server-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
Copy-Item $appdir (Join-Path $tmp "app") -Recurse
Copy-Item $srv (Join-Path $tmp "server") -Recurse
Get-ChildItem $tmp -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
foreach ($x in @("data", ".env")) { $p = Join-Path $tmp "server\$x"; if (Test-Path $p) { Remove-Item $p -Recurse -Force } }
$toml = (Get-Content (Join-Path $tmp "server\fly.toml") -Raw -Encoding UTF8) -replace '(?m)^app = .*$', "app = `"$App`"" -replace '(?m)^primary_region = .*$', "primary_region = `"$Region`""
[IO.File]::WriteAllText((Join-Path $tmp "fly.toml"), $toml, (New-Object Text.UTF8Encoding $false))
Push-Location $tmp
& $fly deploy . --config fly.toml --dockerfile server/Dockerfile --app $App --remote-only --ha=false
$ok = ($LASTEXITCODE -eq 0)
Pop-Location
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
if (-not $ok) { Stop-Here "올리기가 안 됐어요. 위 오류를 보여 주세요 (키 값은 빼고)." }
$url = "https://$App.fly.dev"

function New-Code {
    $out = & $fly ssh console --app $App -C "env CLAUDE_VOICE_DATA=/data python /srv/server/hub.py --new-code" 2>$null
    $m = [regex]::Match(($out -join "`n"), 'CODE:(\d{6})')
    if ($m.Success) { return $m.Groups[1].Value } else { return "" }
}

# 6) 이 PC 붙이기 (번호로. 열쇠는 이 PC 의 .env 에만 저장)
Say "4/5 이 PC 를 서버에 연결" "Cyan"
Start-Sleep -Seconds 5
$code = New-Code
$vpy = Join-Path $base "venv\Scripts\python.exe"
if ($code -and (Test-Path $vpy)) {
    Push-Location $appdir
    & $vpy (Join-Path $appdir "pair_pc.py") $url $code
    Pop-Location
} else {
    Say "   PC 연결 번호를 받지 못했어요. 설정 창 '어디서든'에서 주소 $url 와 새 번호로 연결해 주세요." "Yellow"
}

# 7) 휴대폰용 번호
Say "5/5 휴대폰 연결 번호" "Cyan"
$phone = New-Code
Write-Host ""
Say "다 됐어요." "Green"
Say "휴대폰에서 이 주소를 열고:  $url" "Green"
if ($phone) { Say "이 번호를 넣으세요 (15분 안에, 한 번만):  $phone" "Green" }
else { Say "번호는 PC 설정 창 '어디서든' > 번호 받기로 받으면 돼요." "Yellow" }
Say "그다음 휴대폰 화면에서 '홈 화면에 추가'를 누르면 앱처럼 쓸 수 있어요."
Read-Host "엔터를 누르면 닫혀요"
