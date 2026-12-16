# 클로드 서버를 Fly.io(도쿄)에 올리는 스크립트. 지훈님이 Fly.io 가입·결제 수단 등록을 마친 뒤, 직접 실행할 때만 씀.
# 저장소 맨 위 폴더에서:  powershell -ExecutionPolicy Bypass -File server\deploy_fly.ps1 -App claude-voice-jihun
# 하는 일: 로그인 확인 -> 앱 만들기(없으면) -> 저장 공간 1GB 만들기(없으면) -> 올리기 -> 주소 알려 주기.
# 아무것도 설치하지 않음. flyctl 이 없으면 설치 방법만 알려 주고 멈춤.
param([string]$App = "claude-voice-jihun", [string]$Region = "nrt")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

$fly = Get-Command fly -ErrorAction SilentlyContinue
if (-not $fly) { $fly = Get-Command flyctl -ErrorAction SilentlyContinue }
if (-not $fly) {
    Write-Host "flyctl 이 없어요. 설치는 지훈님이 직접: https://fly.io/docs/flyctl/install/ (설치 후 이 스크립트를 다시 실행)"
    exit 1
}
$fly = $fly.Source

& $fly auth whoami 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Fly.io 로그인 창을 열어요. 브라우저에서 직접 로그인해 주세요."
    & $fly auth login
    if ($LASTEXITCODE -ne 0) { Write-Host "로그인이 안 됐어요. 여기서 멈춰요."; exit 1 }
}

& $fly status --app $App 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "앱 '$App' 을 만들어요 (이름이 이미 쓰이고 있으면 -App 으로 다른 이름을 주세요)."
    & $fly apps create $App
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

$vols = & $fly volumes list --app $App --json | ConvertFrom-Json
if (-not ($vols | Where-Object { $_.name -eq "claude_data" })) {
    Write-Host "대화·메모·키를 둘 저장 공간(1GB)을 도쿄에 만들어요."
    & $fly volumes create claude_data --size 1 --region $Region --app $App --yes
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

& $fly deploy . --config server/fly.toml --dockerfile server/Dockerfile --app $App
if ($LASTEXITCODE -ne 0) { Write-Host "올리기가 안 됐어요. 위 오류를 보여 주세요 (키·토큰 값은 빼고)."; exit 1 }

Write-Host ""
Write-Host "다 됐어요. 휴대폰·PC 에서 이 주소로 들어가세요: https://$App.fly.dev"
Write-Host "처음 들어갈 때 접속 열쇠를 물어요. 아래 줄은 지훈님 화면에만 보여요 (채팅·메신저에 붙이지 마세요):"
& $fly ssh console --app $App -C "cat /data/token"
