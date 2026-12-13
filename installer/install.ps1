# 클로드 음성비서 설치 (설치하기.bat 이 부릅니다)
param([switch]$Update)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$src  = Split-Path -Parent $PSScriptRoot
$base = Join-Path $env:LOCALAPPDATA "ClaudeVoice"
$prog = Join-Path $base "program"
$venv = Join-Path $base "venv"

function Say($m) { Write-Host ""; Write-Host "▶ $m" -ForegroundColor Cyan }
function Ask($m) {
    # 업데이트(-Update)는 누가 지켜보지 않아도 끝나야 하니 묻지 않고 아무것도 바꾸지 않음
    if ($Update) { Write-Host "$m -> 업데이트 중이라 건너뜀"; return $false }
    $a = Read-Host "$m (Y/N)"; return $a -match '^(y|Y|예|네|ㅇ)'
}

Write-Host "==============================================" -ForegroundColor DarkYellow
Write-Host "   클로드 음성비서 설치" -ForegroundColor White
Write-Host "   (창을 닫지 말고 끝날 때까지 기다려 주세요)" -ForegroundColor Gray
Write-Host "==============================================" -ForegroundColor DarkYellow

# 1. 파이썬 찾기 (없으면 설치)
Say "1/6 파이썬 확인"
function Find-Python {
    foreach ($v in "3.12", "3.11") {
        try { $p = & py "-$v" -c "import sys;print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() } } catch {}
    }
    foreach ($d in "Python312", "Python311") {
        $p = Join-Path $env:LOCALAPPDATA "Programs\Python\$d\python.exe"
        if (Test-Path $p) { return $p }
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host "  파이썬 3.12 가 없어서 설치합니다 (마이크로소프트 winget 사용, 약 25MB)."
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    $py = Find-Python
    if (-not $py) { Write-Host "  파이썬 설치를 찾지 못했어요. https://www.python.org 에서 3.12 를 설치한 뒤 다시 실행해 주세요." -ForegroundColor Red; exit 1 }
}
Write-Host "  사용할 파이썬: $py"

# 2. 켜져 있는 이전 버전 끄기
Say "2/6 켜져 있는 음성비서 정리"
Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like "*ClaudeVoice*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# 어제 깔았던 hey-claude 가 같이 켜져 있으면 둘이 동시에 듣게 됨
$heyDirs = @()
foreach ($root in @($env:USERPROFILE, "$env:USERPROFILE\Desktop", "$env:USERPROFILE\바탕 화면", "$env:USERPROFILE\OneDrive\Desktop",
                    "$env:USERPROFILE\OneDrive\바탕 화면", "$env:USERPROFILE\Downloads", "$env:USERPROFILE\Documents", "C:\")) {
    if (-not (Test-Path $root)) { continue }
    Get-ChildItem $root -Directory -Depth 1 -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^hey[-_]?claude' } | ForEach-Object { $heyDirs += $_.FullName }
}
$heyRun = Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -match 'hey[-_]?claude' }
if ($heyDirs.Count -gt 0 -or $heyRun) {
    Write-Host "  어제 설치한 hey-claude 를 찾았어요: $($heyDirs -join ', ')"
    Write-Host "  API 키는 그쪽 .env 에서 자동으로 가져와요. 다시 넣을 필요 없어요."
    if (Ask "  두 비서가 동시에 듣지 않게 hey-claude 를 끄고 자동 시작을 없앨까요? (폴더는 그대로 둬요)") {
        $heyRun | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        foreach ($d in $heyDirs) {
            $rm = Join-Path $d "remove_autostart.bat"
            if (Test-Path $rm) { Start-Process -FilePath $rm -WorkingDirectory $d -Wait -WindowStyle Hidden }
        }
        $startup = [Environment]::GetFolderPath("Startup")
        Get-ChildItem $startup -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'hey[-_ ]?claude' } | Remove-Item -Force
        Write-Host "  hey-claude 를 껐어요."
    }
}

# 3. 프로그램 복사
Say "3/6 프로그램 복사 ($prog)"
New-Item -ItemType Directory -Force -Path $prog | Out-Null
$same = (Resolve-Path $src).Path.TrimEnd('\') -eq (Resolve-Path $prog).Path.TrimEnd('\')
if (-not $same) {
foreach ($d in "app", "config", "installer") {
    $t = Join-Path $prog $d
    if (Test-Path $t) { Remove-Item $t -Recurse -Force }
    Copy-Item (Join-Path $src $d) $t -Recurse
}
Copy-Item (Join-Path $src "requirements.txt") $prog -Force
Copy-Item (Join-Path $src "launcher.py") $prog -Force
Copy-Item (Join-Path $src "VERSION") $prog -Force
Copy-Item (Join-Path $src "README_사용안내.md") $prog -Force -ErrorAction SilentlyContinue
} else { Write-Host "  설치된 폴더에서 실행해서 복사는 건너뛰어요." }
# 예전에 받아 둔 업데이트가 새로 깐 것을 덮지 않게 정리
foreach ($old in "update_staged", "update_ready.json", "update_trial.json") {
    $t = Join-Path $base $old
    if (Test-Path $t) { Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue }
}

# 4. 필요한 부품 설치 (이 컴퓨터 안의 별도 공간에만 설치, 다른 프로그램엔 영향 없음)
Say "4/6 필요한 부품 설치 (몇 분 걸려요)"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) { & $py -m venv $venv }
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --disable-pip-version-check -q --upgrade pip
& $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $prog "requirements.txt")
if ($LASTEXITCODE -ne 0) { Write-Host "  부품 설치에 실패했어요. 인터넷 연결을 확인하고 다시 실행해 주세요." -ForegroundColor Red; exit 1 }

# 5. 음성 모델 받기
Say "5/6 음성 모델 받기 (처음 한 번, 약 550MB)"
& $vpy (Join-Path $prog "app\install_tools.py") models

# 6. 바로가기, 자동 시작, 실행
Say "6/6 바로가기와 자동 시작"
& $vpy (Join-Path $prog "app\install_tools.py") shortcuts
& $vpy (Join-Path $prog "app\install_tools.py") autostart on
$vpyw = Join-Path $venv "Scripts\pythonw.exe"
Start-Process -FilePath $vpyw -ArgumentList "`"$(Join-Path $prog 'launcher.py')`"" -WorkingDirectory $prog
if (-not $Update) {
    Start-Process -FilePath $vpyw -ArgumentList "`"$(Join-Path $prog 'app\settings_gui.py')`"" -WorkingDirectory (Join-Path $prog "app")
}
Write-Host ""
Write-Host "설치 끝! 화면 오른쪽 아래 트레이에 주황색 동그라미가 보이면 켜진 거예요." -ForegroundColor Green
Write-Host "'클로드' 라고 불러 보세요."
