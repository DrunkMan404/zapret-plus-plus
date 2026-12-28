# Файл SHA256SUMS для релиза: по строке на каждый ZapretPlusPlus-*.exe в app\release.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File app\release-sums.ps1
#
# Формат тот же, что у sha256sum: "<64 hex>  <имя файла>". Файл кладётся в релиз рядом
# с exe (gh release create ... app\release\*.exe app\release\SHA256SUMS): updater.py
# сверяет скачанный файл с ним помимо digest, который считает сам GitHub.
# Запускать после подписи и копирования готовых exe: сумма считается с того, что уйдёт в релиз.

$ErrorActionPreference = 'Stop'
# Работает и в Windows PowerShell, запущенной из окружения PowerShell 7
# без модуля Get-FileHash в PSModulePath.
function Get-ReleaseSha256([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
        finally { $stream.Dispose() }
    } finally { $sha.Dispose() }
}

$release = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'release'
$files = @(Get-ChildItem $release -Filter 'ZapretPlusPlus-*.exe' -File -ErrorAction SilentlyContinue)
if ($files.Count -eq 0) {
    Write-Host ('В ' + $release + ' нет ZapretPlusPlus-*.exe - считать нечего.')
    exit 1
}
$lines = @()
foreach ($f in $files) {
    $hash = Get-ReleaseSha256 $f.FullName
    $lines += ($hash + '  ' + $f.Name)
}
# LF и без BOM: так файл читают и sha256sum, и updater.py
[IO.File]::WriteAllText((Join-Path $release 'SHA256SUMS'), (($lines -join "`n") + "`n"),
                        (New-Object Text.UTF8Encoding($false)))
$lines | ForEach-Object { Write-Host $_ }
Write-Host 'Готово: app\release\SHA256SUMS - приложи к релизу.'
