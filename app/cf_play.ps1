# CurseForge 창에서 인스턴스의 Play 버튼을 찾아 누릅니다 (Windows UI Automation, 추가 설치 없음).
# 입력: 환경 변수 CV_INSTANCE (인스턴스 이름), CV_TIMEOUT (초), CV_DUMP (실패 때 화면 요소 목록을 적을 파일)
# 출력: 한 줄 JSON  {"ok": true/false, "step": "..."}
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class CvMouse {
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  public static void Click(int x, int y) { SetCursorPos(x, y); System.Threading.Thread.Sleep(80); mouse_event(2,0,0,0,UIntPtr.Zero); mouse_event(4,0,0,0,UIntPtr.Zero); }
}
"@
[CvMouse]::SetProcessDPIAware() | Out-Null
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.ControlType]
$name = $env:CV_INSTANCE
$deadline = (Get-Date).AddSeconds([int]($env:CV_TIMEOUT))
$PLAY = @('Play', '플레이', '실행', 'Launch')
$NAV = New-Object System.Collections.ArrayList
[void]$NAV.Add([string[]]@('Minecraft', '마인크래프트'))
[void]$NAV.Add([string[]]@('My Modpacks', '내 모드팩', 'Installed', '설치됨'))

function Out-Result($ok, $step) { (@{ ok = $ok; step = $step } | ConvertTo-Json -Compress); exit }

function Find-Window {
  $c = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $CT::Window)
  foreach ($w in $AE::RootElement.FindAll($TS::Children, $c)) { if ($w.Current.Name -match 'CurseForge') { return $w } }
  return $null
}
function All($win) { $win.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition) }
function Center($el) { $r = $el.Current.BoundingRectangle; if ($r.IsEmpty -or $r.Width -le 0) { return $null }; return @([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2)) }
function Press($el) {
  try { $p = $el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern); if ($p) { $p.Invoke(); return $true } } catch {}
  $c = Center $el; if ($c) { [CvMouse]::Click($c[0], $c[1]); return $true }
  return $false
}
function Find-Name($els, $n) {
  foreach ($e in $els) { if ($e.Current.Name -eq $n) { return $e } }
  foreach ($e in $els) { $t = $e.Current.Name; if ($t -and $t.Length -le 80 -and $t -like "*$n*") { return $e } }
  return $null
}
function Find-Play($els, $near) {
  $best = $null; $bd = [double]::MaxValue
  $nc = Center $near
  if (-not $nc) { $nc = @(0, 0) }
  foreach ($e in $els) {
    if ($e.Current.ControlType -ne $CT::Button) { continue }
    $t = ($e.Current.Name + '').Trim()
    if ($PLAY -notcontains $t) { continue }
    $c = Center $e; if (-not $c) { continue }
    $d = [math]::Pow($c[0] - $nc[0], 2) + [math]::Pow($c[1] - $nc[1], 2)
    if ($d -lt $bd) { $bd = $d; $best = $e }
  }
  return $best
}

# 1) 창이 뜰 때까지
$win = $null
while (-not $win -and (Get-Date) -lt $deadline) { $win = Find-Window; if (-not $win) { Start-Sleep -Milliseconds 500 } }
if (-not $win) { Out-Result $false 'no_window' }
try { $h = [IntPtr]$win.Current.NativeWindowHandle; [CvMouse]::ShowWindow($h, 9) | Out-Null; [CvMouse]::SetForegroundWindow($h) | Out-Null } catch {}

# 2) 인스턴스 이름이 보일 때까지 (안 보이면 Minecraft -> 내 모드팩 으로 이동해 봄)
$navStep = 0; $target = $null
while ((Get-Date) -lt $deadline) {
  $els = All $win
  $target = Find-Name $els $name
  if ($target) { break }
  if ($navStep -lt $NAV.Count) {
    foreach ($n in $NAV[$navStep]) { $e = Find-Name $els $n; if ($e) { Press $e | Out-Null; break } }
    $navStep++
  }
  Start-Sleep -Milliseconds 800
}
if (-not $target) {
  if ($env:CV_DUMP) { $(foreach ($e in (All $win)) { "{0}`t{1}" -f $e.Current.ControlType.ProgrammaticName, $e.Current.Name }) | Select-Object -First 400 | Set-Content -Encoding UTF8 $env:CV_DUMP }
  Out-Result $false 'no_instance'
}

# 3) Play 버튼: 이미 보이면 누르고, 아니면 카드 위에 마우스를 올려 나타나게 한 뒤
$play = Find-Play (All $win) $target
if (-not $play) {
  $c = Center $target
  if ($c) { [CvMouse]::SetCursorPos($c[0], $c[1]) | Out-Null; Start-Sleep -Milliseconds 600 }
  $play = Find-Play (All $win) $target
}
if (-not $play) {
  if ($env:CV_DUMP) { $(foreach ($e in (All $win)) { "{0}`t{1}" -f $e.Current.ControlType.ProgrammaticName, $e.Current.Name }) | Select-Object -First 400 | Set-Content -Encoding UTF8 $env:CV_DUMP }
  Out-Result $false 'no_play_button'
}
if (Press $play) { Out-Result $true 'pressed' }
Out-Result $false 'press_failed'
