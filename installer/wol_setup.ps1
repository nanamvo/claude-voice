# 클로드 원격 켜기 준비 (Wake-on-LAN). 지훈님이 설정 창에서 '원격 켜기 준비'를 누른 때만 관리자 권한으로 실행됨.
# 하는 일: 유선 랜카드의 '매직 패킷으로 깨우기' 켜기, 꺼진 상태에서 깨우기 켜기(지원하는 경우), 빠른 시작 끄기.
# 설치하는 것은 없음. 바이오스와 공유기 설정은 직접 해 주셔야 함.
$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$base = Join-Path $env:LOCALAPPDATA "ClaudeVoice"
Write-Host ""
Write-Host "  원격 켜기 준비를 시작해요." -ForegroundColor Cyan
Write-Host ""

$wired = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {
    $_.PhysicalMediaType -eq "802.3" -or ($_.InterfaceDescription -notmatch "Wi-?Fi|Wireless|WLAN|802\.11|Bluetooth")
} | Where-Object { $_.InterfaceDescription -notmatch "Wi-?Fi|Wireless|WLAN|802\.11|Bluetooth|Virtual|VPN" })

$result = @{ ready = $false; wired_connected = $false; adapters = @() }
if ($wired.Count -eq 0) {
    Write-Host "  유선 랜카드를 찾지 못했어요. 원격 켜기는 랜선 연결이 필요해요." -ForegroundColor Yellow
} else {
    foreach ($a in $wired) {
        $name = $a.Name
        $ok = $true
        try { Set-NetAdapterPowerManagement -Name $name -WakeOnMagicPacket Enabled -ErrorAction Stop } catch { $ok = $false }
        foreach ($kw in @("*WakeOnMagicPacket", "S5WakeOnLan", "WakeFromS5", "*ModernStandbyWoLMagicPacket")) {
            $p = Get-NetAdapterAdvancedProperty -Name $name -RegistryKeyword $kw -ErrorAction SilentlyContinue
            if ($p) { try { Set-NetAdapterAdvancedProperty -Name $name -RegistryKeyword $kw -RegistryValue 1 -ErrorAction Stop } catch {} }
        }
        try { & powercfg /deviceenablewake "$($a.InterfaceDescription)" 2>$null | Out-Null } catch {}
        $up = ($a.Status -eq "Up")
        if ($up) { $result.wired_connected = $true }
        $result.adapters += @{ name = $a.InterfaceDescription; mac = $a.MacAddress; connected = $up; wake_set = $ok }
        $state = if ($up) { "연결됨" } else { "랜선 안 꽂힘" }
        $mark = if ($ok) { "켬" } else { "못 켬" }
        Write-Host ("  랜카드: {0}  ({1})" -f $a.InterfaceDescription, $state)
        Write-Host ("    매직 패킷으로 깨우기: {0}   MAC 주소: {1}" -f $mark, $a.MacAddress)
        if ($ok -and $up) { $result.ready = $true }
    }
}

try {
    New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power" -Name HiberbootEnabled `
        -PropertyType DWord -Value 0 -Force -ErrorAction Stop | Out-Null
    Write-Host "  빠른 시작: 껐어요 (꺼진 PC를 깨우려면 꺼야 해요)"
    $result.fast_startup_off = $true
} catch {
    Write-Host "  빠른 시작을 끄지 못했어요." -ForegroundColor Yellow
    $result.fast_startup_off = $false
}

try {
    New-Item -ItemType Directory -Force -Path $base | Out-Null
    ($result | ConvertTo-Json -Depth 4) | Set-Content -Encoding UTF8 (Join-Path $base "wol_status.json")
} catch {}

Write-Host ""
if ($result.ready) { Write-Host "  PC 쪽 준비는 끝났어요." -ForegroundColor Green }
elseif (-not $result.wired_connected) { Write-Host "  랜선을 꽂은 뒤에 다시 눌러 주세요. 와이파이로는 꺼진 PC를 깨우기 어려워요." -ForegroundColor Yellow }
Write-Host ""
Write-Host "  남은 일 (직접 해 주셔야 해요):"
Write-Host "   1) PC를 다시 켤 때 F2나 Del로 바이오스에 들어가 Advanced > APM Configuration 에서"
Write-Host "      ErP Ready = Disabled, Power On By PCI-E = Enabled 로 바꾸고 F10으로 저장"
Write-Host "   2) 이 PC에서 공유기 관리 페이지(보통 192.168.0.1) > 고급 설정 > 특수기능 > WOL 기능 에서"
Write-Host "      '현재 접속된 PC의 MAC주소로 설정'을 체크하고 추가"
Write-Host "   3) 휴대폰에 ipTIME 공식 'ipTIME WOL' 앱을 깔고 공유기를 등록"
Write-Host ""
Read-Host "  창을 닫으려면 Enter"
