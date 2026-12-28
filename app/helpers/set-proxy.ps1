# Ставит системный прокси ПРАВИЛЬНО. Прав администратора не нужно.
#
#   .\set-proxy.ps1              -> на xray, 127.0.0.1:10819
#   .\set-proxy.ps1 -Server 127.0.0.1:10809  -> на Happ
#   .\set-proxy.ps1 -Off         -> без прокси
#
# ЗАЧЕМ ОТДЕЛЬНЫЙ СКРИПТ. Значения ProxyEnable/ProxyServer/AutoConfigURL —
# это витрина. Настоящее хранилище WinINET — бинарный блоб
# DefaultConnectionSettings в подразделе Connections. Если поправить только
# витрину, Windows при следующей загрузке восстановит настройки из блоба.
# Ровно так и случилось: вернулся PAC file:///C:/xray/proxy.pac,
# Chromium-приложения ушли напрямую и упёрлись в блокировку.

param(
    [string]$Server = '127.0.0.1:10819',
    [switch]$Off
)

$isKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$connKey = $isKey + '\Connections'
$bypass = 'localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;' +
          '172.21.*;172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;' +
          '172.28.*;172.29.*;172.30.*;172.31.*;192.168.*;<local>'

$enc = [System.Text.Encoding]::ASCII

# счётчик обязан расти, иначе WinINET может не заметить правку
$counter = 1
$cur = (Get-ItemProperty $connKey -Name DefaultConnectionSettings -ErrorAction SilentlyContinue).DefaultConnectionSettings
if ($cur -and $cur.Length -ge 8) { $counter = [BitConverter]::ToInt32($cur, 4) + 1 }

# 1 = напрямую, 2 = ручной прокси, 4 = PAC. PAC нам не нужен никогда.
$flags = 2
if ($Off) { $flags = 1 }

$blob = New-Object System.Collections.Generic.List[byte]
$blob.AddRange([BitConverter]::GetBytes([int]70))
$blob.AddRange([BitConverter]::GetBytes([int]$counter))
$blob.AddRange([BitConverter]::GetBytes([int]$flags))
$s = $enc.GetBytes($(if ($Off) { '' } else { $Server }))
$blob.AddRange([BitConverter]::GetBytes([int]$s.Length)); $blob.AddRange($s)
$b = $enc.GetBytes($bypass)
$blob.AddRange([BitConverter]::GetBytes([int]$b.Length)); $blob.AddRange($b)
$blob.AddRange([BitConverter]::GetBytes([int]0))   # длина PAC = 0
$blob.AddRange((New-Object byte[] 32))
$bytes = $blob.ToArray()

Set-ItemProperty $connKey -Name DefaultConnectionSettings -Value $bytes -Type Binary
Set-ItemProperty $connKey -Name SavedLegacySettings -Value $bytes -Type Binary

if ($Off) {
    Set-ItemProperty $isKey -Name ProxyEnable -Value 0
} else {
    Set-ItemProperty $isKey -Name ProxyEnable -Value 1
    Set-ItemProperty $isKey -Name ProxyServer -Value $Server
}
Remove-ItemProperty $isKey -Name AutoConfigURL -ErrorAction SilentlyContinue

$check = Get-ItemProperty $isKey
$blobNow = (Get-ItemProperty $connKey -Name DefaultConnectionSettings).DefaultConnectionSettings
$hasPac = ([System.Text.Encoding]::ASCII.GetString($blobNow)) -match 'proxy\.pac'
Write-Host ('витрина: ProxyEnable=' + $check.ProxyEnable + ' ProxyServer=' + $check.ProxyServer +
            ' AutoConfigURL=' + $check.AutoConfigURL)
Write-Host ('блоб: счётчик ' + $counter + ', флаги ' + $flags + ', PAC внутри: ' + $hasPac)
Write-Host 'Браузер и Claude Code перезапустить, чтобы подхватили.'
