# Сборка panel.exe. Прав администратора не нужно.
#
#   powershell -ExecutionPolicy Bypass -File "C:\xray\app\build.ps1"
#
# Скрипт сам найдёт Python, при необходимости поставит его через winget,
# доставит PyInstaller и соберёт один самодостаточный exe. На машине
# пользователя после этого Python уже не нужен: интерпретатор внутри.

#   -CheckOnly   только проверить, что в exe не попадёт лишнее (ключи, личные файлы), и выйти.
#
# Необязательная цифровая подпись exe (docs/signing.md). Включается переменными окружения:
#   ZAPRETPP_SIGN_PFX + ZAPRETPP_SIGN_PASSWORD   файл сертификата .pfx и его пароль, или
#   ZAPRETPP_SIGN_THUMBPRINT                     сертификат из хранилища CurrentUser\My
#   ZAPRETPP_SIGN_TIMESTAMP                      сервер времени (по умолчанию DigiCert)
# Не заданы - сборка идёт без подписи, как раньше. Заданы, но подпись не вышла - сборка падает.
param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$app = Split-Path -Parent $MyInvocation.MyCommand.Path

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

# Включаем только перечисленные ресурсы. Никаких локальных профилей и ключей.
$resources = @{
    payload = @('xray-version.txt', 'zapret-version.txt', 'xray-core.zip', 'zapret.zip')
    helpers = @('autopick.ps1', 'icon.ico', 'set-proxy.ps1')
    static = @('app.js', 'domain_tools.js', 'dpi.js', 'i18n.js', 'index.html',
               'interactions.js', 'routes.js', 'safety.js', 'servers.js', 'style.css',
               'system.js', 'tray.js', 'ui.js')
}
# SHA-256 опубликованных архивов XTLS/Xray-core и Flowseal/zapret-discord-youtube.
$archives = @{}
foreach ($line in Get-Content -LiteralPath (Join-Path $app 'archives.sha256')) {
    if ($line -cnotmatch '^([0-9a-f]{64})  (xray-core\.zip|zapret\.zip)$') {
        throw 'Некорректная запись в archives.sha256'
    }
    $archives[$Matches[2]] = $Matches[1]
}
if ($archives.Count -ne 2) { throw 'В archives.sha256 должны быть суммы обоих архивов' }

function Test-BundleSecrets {
    $problems = @()
    $patterns = @(
        @('ссылка с ключом (vless/trojan://UUID@)', '(?i)(vless|trojan)://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'),
        @('классический токен GitHub (ghp_/gho_/ghu_/ghs_)', 'gh[pousr]_[A-Za-z0-9]{20,}'),
        @('токен github_pat_', 'github_pat_[A-Za-z0-9_]{20,}'),
        @('закрытый ключ (BEGIN ... PRIVATE KEY)', '-----BEGIN [A-Z ]*PRIVATE KEY-----')
    )
    $zipCount = 0
    foreach ($dir in $resources.Keys) {
        $root = Join-Path $app $dir
        if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            $problems += "$dir - ссылка на другую папку"
            continue
        }
        foreach ($f in @(Get-ChildItem -LiteralPath $root -Force)) {
            if ($f.PSIsContainer -or ($f.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                $resources[$dir] -cnotcontains $f.Name) {
                $problems += ($dir + '\' + $f.Name + ': лишний файл, каталог или ссылка')
                continue
            }
            if ($archives.ContainsKey($f.Name)) {
                $zipCount++
                if ((Get-ReleaseSha256 $f.FullName) -ne $archives[$f.Name]) {
                    $problems += ($f.Name + ': не совпадает SHA-256')
                }
                continue
            }
            if ($f.Extension -eq '.ico') { continue }
            $text = [IO.File]::ReadAllText($f.FullName)
            foreach ($p in $patterns) {
                if ($text -match $p[1]) {
                    $problems += ($dir + '\' + $f.Name + ': ' + $p[0])
                }
            }
        }
    }
    if ($zipCount -eq 1) { $problems += 'Для full нужны оба архива, для lite уберите оба.' }
    return $problems
}

$bundleProblems = @(Test-BundleSecrets)
if ($bundleProblems.Count -gt 0) {
    foreach ($m in $bundleProblems) { Write-Host ('ОШИБКА: ' + $m) }
    Write-Host 'Сборка остановлена: в exe попало бы лишнее.'
    exit 1
}
if ($CheckOnly) {
    Write-Host 'Проверка состава сборки: лишнего нет.'
    exit 0
}

function Find-Python {
    if ($env:VIRTUAL_ENV) {
        $venvPython = Join-Path $env:VIRTUAL_ENV 'Scripts\python.exe'
        if (Test-Path -LiteralPath $venvPython) { return $venvPython }
    }
    # Сначала обычные места установки: они надёжнее, чем PATH,
    # который в свежем окне может ещё не обновиться после winget.
    $places = @(
        "$env:LOCALAPPDATA\Programs\Python",
        "$env:ProgramFiles",
        'C:\'
    )
    foreach ($base in $places) {
        if (-not (Test-Path $base)) { continue }
        # @() обязательны: если найден ровно один путь, PowerShell отдаёт
        # строку, и $found[0] вернёт первый СИМВОЛ, то есть букву диска
        $found = @(Get-ChildItem $base -Directory -Filter 'Python*' -ErrorAction SilentlyContinue |
                   ForEach-Object { Join-Path $_.FullName 'python.exe' } |
                   Where-Object { Test-Path $_ } |
                   Sort-Object -Descending)
        if ($found.Count -gt 0) { return $found[0] }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { return $cmd.Source }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host 'Python не найден.'
    $answer = Read-Host 'Поставить его через winget? (д/н)'
    if ($answer -notmatch '^[дyдаy]') {
        Write-Host 'Без Python собрать нечего. Выхожу.'
        exit 1
    }
    # Заглушки из Microsoft Store мешают: они делают вид, что python есть,
    # а на деле открывают магазин. Ставим настоящий.
    & winget install -e --id Python.Python.3.13 --accept-source-agreements --accept-package-agreements
    Start-Sleep -Seconds 3
    $python = Find-Python
    if (-not $python) {
        Write-Host 'Python поставился, но не нашёлся. Открой новое окно PowerShell и запусти скрипт снова.'
        exit 1
    }
}
Write-Host ('Python: ' + $python)

# Проверку и установку держим при ErrorActionPreference = Continue.
# При Stop любая строчка, которую python пишет в stderr, становится
# обрывающей ошибкой - и скрипт падал на «No module named PyInstaller»
# вместо того, чтобы его поставить. То есть сборка не заводилась ровно
# на той машине, где PyInstaller ещё нет.
$prev = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& $python -c 'import PyInstaller' *> $null
$hasPyInstaller = ($LASTEXITCODE -eq 0)
if (-not $hasPyInstaller) {
    Write-Host 'Ставлю PyInstaller...'
    $pipArgs = @('install', '--disable-pip-version-check', '--no-input', 'pyinstaller')
    if (-not $env:VIRTUAL_ENV) { $pipArgs += '--user' }
    & $python -m pip @pipArgs
    $installed = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prev
    if (-not $installed) { Write-Host 'Не удалось поставить PyInstaller'; exit 1 }
} else {
    $ErrorActionPreference = $prev
}
$version = (& $python -m PyInstaller --version) -join ''
Write-Host ('PyInstaller: ' + $version)

$work = Join-Path $env:TEMP ('panel-build-' + [guid]::NewGuid().ToString('N'))
$dataArgs = @()
foreach ($dir in $resources.Keys) {
    foreach ($name in $resources[$dir]) {
        $file = Join-Path $app "$dir\$name"
        if ($archives.ContainsKey($name) -and -not (Test-Path -LiteralPath $file)) { continue }
        $dataArgs += @('--add-data', "$file;$dir")
    }
}
Write-Host 'Собираю...'
# --noupx: сжатие UPX заметно повышает шанс ложного срабатывания антивируса,
#          а выигрыш в размере тут ни к чему.
# --version-file: подписи у сборки нет, но пусть у файла хотя бы будут
#          нормальные сведения о версии - безымянные exe подозревают чаще.
& $python -m PyInstaller --noconfirm --onefile --noconsole --noupx `
    --name panel `
    --version-file "$app\version.txt" `
    --icon "$app\helpers\icon.ico" `
    @dataArgs `
    --distpath "$work\dist" --workpath "$work\build" --specpath $work `
    "$app\server.py"
$built = ($LASTEXITCODE -eq 0)
if (-not $built) { Write-Host 'Сборка не удалась'; exit 1 }

$exe = Join-Path "$work\dist" 'panel.exe'
if (-not (Test-Path $exe)) { Write-Host 'exe не появился'; exit 1 }

# Подпись (необязательная, см. шапку и docs/signing.md). Сертификат не создаём и не
# покупаем: берём тот, что задал владелец. Подписываем до копирования в app\.
$signPfx = $env:ZAPRETPP_SIGN_PFX
$signThumb = $env:ZAPRETPP_SIGN_THUMBPRINT
if ($signPfx -or $signThumb) {
    $cert = $null
    try {
        if ($signPfx) {
            $cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2($signPfx, $env:ZAPRETPP_SIGN_PASSWORD)
        } else {
            $cert = Get-Item ('Cert:\CurrentUser\My\' + $signThumb) -ErrorAction Stop
        }
    } catch {
        Write-Host ('Подпись запрошена, но сертификат не открылся: ' + $_.Exception.Message)
        exit 1
    }
    if (-not $cert.HasPrivateKey -or $cert.NotAfter -lt (Get-Date)) {
        Write-Host 'Подпись запрошена, но у сертификата нет закрытого ключа или он просрочен'
        exit 1
    }
    $stamp = $env:ZAPRETPP_SIGN_TIMESTAMP
    if (-not $stamp) { $stamp = 'http://timestamp.digicert.com' }
    $sig = Set-AuthenticodeSignature -FilePath $exe -Certificate $cert -TimestampServer $stamp -HashAlgorithm SHA256
    $sig = Get-AuthenticodeSignature $exe
    $trusted = ($sig.Status -eq 'Valid') -or ($env:ZAPRETPP_SIGN_ALLOW_UNTRUSTED -eq '1' -and $sig.SignerCertificate)
    if (-not $trusted) {
        Write-Host ('Подпись не легла (статус: ' + $sig.Status + '). Сборка остановлена, неподписанный exe не выдаю.')
        exit 1
    }
    Write-Host ('exe подписан: ' + $sig.SignerCertificate.Subject + ' (статус ' + $sig.Status + ')')
} else {
    Write-Host 'Подпись не задана (ZAPRETPP_SIGN_PFX / ZAPRETPP_SIGN_THUMBPRINT): exe будет без подписи.'
}

$target = Join-Path $app 'panel.exe'
try {
    Copy-Item $exe $target -Force -ErrorAction Stop
} catch {
    # Запущенный exe перезаписать нельзя, зато можно переименовать:
    # Windows это разрешает, и файл освобождается под новое имя.
    $old = Join-Path $app ('panel.old.' + (Get-Date -Format 'HHmmss') + '.exe')
    Rename-Item $target $old -Force
    Copy-Item $exe $target -Force
    Write-Host ('Панель была запущена, старый файл отложен: ' + (Split-Path $old -Leaf))
}
Get-ChildItem $app -Filter 'panel.old.*.exe' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-5) } |
    Remove-Item -Force -ErrorAction SilentlyContinue
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue

$size = [math]::Round((Get-Item (Join-Path $app 'panel.exe')).Length / 1MB, 1)
Write-Host ''
Write-Host ('Готово: ' + (Join-Path $app 'panel.exe') + ", $size МБ")
Write-Host 'Python на машине пользователя больше не нужен - он внутри exe.'
Write-Host 'К релизу приложи SHA256SUMS: powershell -File app\release-sums.ps1 (после копирования full и lite в app\release).'
