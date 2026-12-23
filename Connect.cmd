@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Keep paths out of the PowerShell source. Windows prompts for the password.
set "INKRELAY_CHAT=%~dp0chat.html"
set "INKRELAY_ADDRESS=%~1"
for /f "tokens=2 delims=:" %%P in ('chcp') do set "INKRELAY_CP=%%P"
chcp 65001 >nul
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "function Find-InboxDrive($share) {" ^
  "  Get-SmbMapping | Where-Object { $_.LocalPath -match '^[A-Z]:$' -and $_.RemotePath -eq $share } | Select-Object -First 1 -ExpandProperty LocalPath" ^
  "};" ^
  "try {" ^
  "  $page = [uri]::new($env:INKRELAY_CHAT);" ^
  "  if ($page.IsUnc -or -not [IO.File]::Exists($env:INKRELAY_CHAT)) { throw '请先把完整压缩包解压到本机。Connect.cmd 和 chat.html 要放在一起。' };" ^
  "  $browser = foreach ($base in (@(${env:ProgramFiles(x86)}, $env:ProgramFiles, $env:LOCALAPPDATA) | Where-Object { $_ })) {" ^
  "    Join-Path $base 'Microsoft\Edge\Application\msedge.exe';" ^
  "    Join-Path $base 'Google\Chrome\Application\chrome.exe';" ^
  "  };" ^
  "  $exe = $browser | Where-Object { [IO.File]::Exists($_) } | Select-Object -First 1;" ^
  "  $address = $env:INKRELAY_ADDRESS;" ^
  "  if (-not $address) { $address = Read-Host '输入 Mac 的 IP、主机名或共享地址（如 \\100.80.12.34\InkRelay-Inbox）' };" ^
  "  $address = $address.Trim().TrimEnd('\');" ^
  "  if (-not $address.Contains('\')) { $address = '\\' + $address + '\InkRelay-Inbox' };" ^
  "  if (-not $address.StartsWith('\\')) { throw '请输入主机名、IP 或完整的共享地址。' };" ^
  "  $parts = $address.Substring(2).Split('\');" ^
  "  if ($parts.Count -notin 2,3 -or $parts[0] -notmatch '^[a-z0-9][a-z0-9.-]{0,252}$' -or $parts[0].Contains('..') -or $parts[0].EndsWith('.')) { throw '请核对主机名和共享名。共享名后最多带一层收件箱目录。' };" ^
  "  foreach ($name in $parts[1..($parts.Count-1)]) {" ^
  "    if ($name -notmatch '^[\p{L}\p{N}_-][\p{L}\p{N}_.() -]{0,127}$' -or $name.EndsWith('.') -or $name.EndsWith(' ')) { throw '请检查目录名。可使用中英文、数字、短横线和下划线。' }" ^
  "  };" ^
  "  $share = '\\' + $parts[0] + '\' + $parts[1];" ^
  "  Write-Host ('InkRelay  /  ' + $address);" ^
  "  $drive = Find-InboxDrive $share;" ^
  "  if (-not $drive) {" ^
  "    $account = (Read-Host '输入 Mac 的共享账户名（下一步输入密码时不会显示字符）').Trim();" ^
  "    if ($account -notmatch '^[\p{L}\p{N}_.@ -]{1,128}$') { throw '请使用 Mac 上的共享账户短名称。' };" ^
  "    & ($env:SystemRoot + '\System32\net.exe') use '*' $share '*' ('/user:' + $account) '/persistent:no';" ^
  "    if ($LASTEXITCODE -ne 0) { throw '连接失败。请检查两端网络、文件共享和账户。若显示 1219，请在资源管理器中核对已有连接使用的账户。' };" ^
  "    $drive = Find-InboxDrive $share;" ^
  "    if (-not $drive) { throw 'Windows 未返回盘符。请在文件资源管理器中检查网络驱动器。' };" ^
  "  };" ^
  "  $root = $drive + '\';" ^
  "  if ($parts.Count -eq 3) { $root += $parts[2] + '\' };" ^
  "  $marker = [IO.FileInfo]::new($root + '.inkrelay-id');" ^
  "  $inbox = [IO.FileInfo]::new($root + 'prompt.md');" ^
  "  if (-not $marker.Exists -or -not $inbox.Exists -or $marker.Length -ne 32) { throw ($root + ' 缺少有效的 .inkrelay-id 或 prompt.md。请在 Mac 上启动 InkRelay 并核对共享路径。') };" ^
  "  if (($marker.Attributes -bor $inbox.Attributes -bor [IO.File]::GetAttributes($root)) -band [IO.FileAttributes]::ReparsePoint) { throw '收件箱和标记不能是符号链接。' };" ^
  "  if ([IO.File]::ReadAllText($marker.FullName) -cnotmatch '^[a-f0-9]{32}$') { throw '收件箱标记有误，请核对共享目录。' };" ^
  "  Write-Host ('请在 Chat 中选择 ' + $root + ' 并允许读写。') -ForegroundColor Green;" ^
  "  if ($exe) { Start-Process -FilePath $exe -ArgumentList $page.AbsoluteUri } else { Start-Process -FilePath $env:INKRELAY_CHAT };" ^
  "} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }"
set "INKRELAY_RESULT=%errorlevel%"
if defined INKRELAY_CP chcp %INKRELAY_CP% >nul
if not defined INKRELAY_ADDRESS pause
exit /b %INKRELAY_RESULT%
