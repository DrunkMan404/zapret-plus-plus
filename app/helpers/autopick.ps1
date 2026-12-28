# Подбор стратегии zapret. Запускается панелью с правами администратора.
#
#   autopick.ps1 -Plan <план.json> -Log <итог.txt>
#
# Проверяем то же, что официальный тест zapret («test zapret.ps1», режим
# Standard): каждый адрес из utils\targets.txt тремя запросами - HTTP/1.1,
# TLS 1.2 и TLS 1.3. Счёт в тех же единицах, «36 из 36», так что его можно
# положить рядом с официальным и сравнить.
#
# Отличия от официального теста - там, где он ошибается:
#   * при равном счёте он называет лучшей первую попавшуюся стратегию из
#     хеш-таблицы, то есть порядок случайный. Мы гоняем равных вторым кругом:
#     страницы качаются целиком, а не одним заголовком. Так ловится обрыв
#     соединения на 16-20 КБ, который рукопожатие не показывает. Если и тут
#     поровну - берём самую быструю;
#   * запросы идут мимо системного прокси (--noproxy). Панель выставляет
#     HTTPS_PROXY, и curl официального теста ходит через туннель;
#   * службу не надо снимать руками, и она не пропадает после проверки:
#     победитель ставится сразу, а при сбое возвращается прежняя.

param([string]$Plan, [string]$Log)

$ErrorActionPreference = 'Continue'
$cfg = Get-Content -LiteralPath $Plan -Raw -Encoding UTF8 | ConvertFrom-Json
$curl = Join-Path $env:SystemRoot 'System32\curl.exe'
$svcKey = 'HKLM:\SYSTEM\CurrentControlSet\Services\zapret'
$inv = [Globalization.CultureInfo]::InvariantCulture

function Say([string]$text) {
    Add-Content -LiteralPath $cfg.progress -Value $text -Encoding UTF8
}

function Finish([string]$text) {
    $text | Out-File -FilePath $Log -Encoding utf8
}

function Stop-Winws {
    Get-Process winws, winws2 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 30; $i++) {
        if (-not (Get-Process winws, winws2 -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 150
    }
}

function Install-Zapret([string]$bin, [string]$name) {
    if (Get-Service zapret -ErrorAction SilentlyContinue) {
        Stop-Service zapret -Force -ErrorAction SilentlyContinue
        & sc.exe delete zapret | Out-Null
        Start-Sleep -Seconds 2
    }
    # Драйвер WinDivert регистрируется по абсолютному пути к .sys - снимаем,
    # чтобы он не остался привязан к прежней папке. Ошибка здесь не смертельна.
    try {
        Stop-Service WinDivert -Force -ErrorAction SilentlyContinue
        & sc.exe delete WinDivert 2>$null | Out-Null
        Start-Sleep -Seconds 2
    } catch { }
    New-Service -Name 'zapret' -BinaryPathName $bin -DisplayName 'zapret' -StartupType Automatic -ErrorAction Stop | Out-Null
    if ($name) {
        New-ItemProperty -Path $svcKey -Name 'zapret-discord-youtube' -Value $name -PropertyType String -Force | Out-Null
    }
    Start-Service zapret -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    $s = Get-Service zapret -ErrorAction SilentlyContinue
    if (-not $s -or $s.Status -ne 'Running') { Start-Service zapret -ErrorAction Stop }
}

$modes = @(
    @{ l = 'HTTP';   a = @('--http1.1') },
    @{ l = 'TLS1.2'; a = @('--tlsv1.2', '--tls-max', '1.2') },
    @{ l = 'TLS1.3'; a = @('--tlsv1.3', '--tls-max', '1.3') }
)
$fullGet = @(@{ l = 'GET'; a = @() })

# Все проверки одним вызовом curl, параллельно: 36 запросов укладываются
# в несколько секунд, а не в минуту. Подпись каждой строки задаём прямо
# в -w - по ней видно, какая проверка чем кончилась.
function Invoke-Checks([bool]$head, [int]$timeout, $useModes) {
    $a = @('-Z', '--parallel-max', '48')
    $first = $true
    foreach ($t in $cfg.targets) {
        foreach ($m in $useModes) {
            if (-not $first) { $a += '--next' }
            $first = $false
            $a += @('-s', '--noproxy', '*', '-m', "$timeout", '--connect-timeout', '2', '-o', 'NUL',
                    '-w', ($m.l + '|' + $t.name + '|%{exitcode}|%{time_total}|%{size_download}\n'))
            if ($head) { $a += '-I' }
            $a += $m.a
            $a += $t.url
        }
    }
    $res = @()
    foreach ($line in @(& $curl @a 2>$null)) {
        $p = ([string]$line).Split('|')
        if ($p.Count -lt 5) { continue }
        $res += [pscustomobject]@{
            mode = $p[0]; name = $p[1]; ok = ($p[2] -eq '0')
            time = [double]::Parse($p[3], $inv)
        }
    }
    return , $res
}

function Start-Strategy($s) {
    # Две попытки: если прежний winws ещё не отпустил драйвер, новый падает
    # сразу при старте - раньше это писалось как «стратегия не работает».
    $exe = if ($s.exe) { $s.exe } else { $cfg.exe }
    for ($try = 0; $try -lt 2; $try++) {
        $p = Start-Process -FilePath $exe -ArgumentList $s.args -WorkingDirectory (Split-Path $exe) -PassThru -WindowStyle Hidden
        Start-Sleep -Milliseconds 1500
        if (-not $p.HasExited) { return '' }
        $code = $p.ExitCode
        Stop-Winws
        Start-Sleep -Seconds 1
    }
    return ('winws не запустился, код ' + $code)
}

function Sum-Time($rows) {
    $sum = 0.0
    foreach ($r in $rows) { $sum += $r.time }
    return $sum
}

$prevImage = ''; $prevName = ''
$k = Get-ItemProperty $svcKey -ErrorAction SilentlyContinue
if ($k) { $prevImage = [string]$k.ImagePath; $prevName = [string]$k.'zapret-discord-youtube' }

function Restore-Previous {
    if ($prevImage -and -not (Get-Service zapret -ErrorAction SilentlyContinue)) {
        try { Install-Zapret $prevImage $prevName } catch { }
    }
}

try {
    Stop-Service zapret -Force -ErrorAction SilentlyContinue
    Stop-Winws
    Start-Sleep -Seconds 1

    $max = $cfg.targets.Count * $modes.Count
    $base = Invoke-Checks $true 4 $modes
    $baseOk = @($base | Where-Object { $_.ok }).Count
    $closed = @()
    foreach ($t in $cfg.targets) {
        if (@($base | Where-Object { $_.name -eq $t.name -and $_.ok }).Count -lt $modes.Count) { $closed += $t.name }
    }
    Say ('0|без zapret|' + $baseOk + '/' + $max)

    $rows = @()
    foreach ($s in $cfg.plan) {
        $note = Start-Strategy $s
        $score = 0; $time = 0.0
        if (-not $note) {
            $good = @((Invoke-Checks $true 4 $modes) | Where-Object { $_.ok })
            $score = $good.Count
            $time = Sum-Time $good
        }
        Stop-Winws
        $rows += [pscustomobject]@{ name = $s.name; plan = $s; r1 = $score; r2 = -1; t = $time; note = $note
                                    cur = ($prevName -and $s.name -eq $prevName) }
        Say ('1|' + $s.name + '|' + $score + '/' + $max)
    }

    $top = ($rows | Measure-Object -Property r1 -Maximum).Maximum
    $leaders = @($rows | Where-Object { $_.r1 -eq $top })
    $max2 = $cfg.targets.Count * 2

    if ($top -gt $baseOk -and $leaders.Count -gt 1) {
        Say ('T|' + $leaders.Count)
        foreach ($row in $leaders) {
            $note = Start-Strategy $row.plan
            $ok2 = 0; $t2 = 0.0
            if (-not $note) {
                for ($pass = 0; $pass -lt 2; $pass++) {
                    $good = @((Invoke-Checks $false 8 $fullGet) | Where-Object { $_.ok })
                    $ok2 += $good.Count
                    $t2 += Sum-Time $good
                }
            }
            Stop-Winws
            $row.r2 = $ok2; $row.t = $t2
            Say ('2|' + $row.name + '|' + $ok2 + '/' + $max2)
        }
    }

    # Текущая стратегия среди лучших остаётся на месте: менять её ради доли
    # секунды - это лишняя переустановка службы и лишний повод гадать,
    # почему всё поменялось. Время решает, только если текущей среди лучших нет.
    $order = @($rows | Sort-Object @{ Expression = 'r1';  Descending = $true },
                                   @{ Expression = 'r2';  Descending = $true },
                                   @{ Expression = 'cur'; Descending = $true },
                                   @{ Expression = 't';   Descending = $false })
    $best = $order[0]

    $lines = @()
    $lines += ('Проверка как в официальном тесте zapret: ' + $cfg.targets.Count +
               ' адресов из targets.txt, каждый по HTTP, TLS 1.2 и TLS 1.3.')
    $lines += ('Без zapret: ' + $baseOk + ' из ' + $max +
               $(if ($closed.Count) { ', не открываются: ' + ($closed -join ', ') } else { ', закрытого нет' }))
    $lines += ''
    $lines += ('{0,-30} {1,9} {2,9} {3,8}' -f 'Стратегия', 'Проверки', 'Загрузка', 'Время')
    foreach ($r in $order) {
        $r2 = '-'; if ($r.r2 -ge 0) { $r2 = '' + $r.r2 + '/' + $max2 }
        $tt = '-'; if ($r.r1 -gt 0) { $tt = ($r.t).ToString('0.0', $inv) + ' с' }
        $mark = ''; if ($r -eq $best -and $top -gt $baseOk) { $mark = '  <- выбрана' }
        elseif ($r.cur) { $mark = '  (стояла до подбора)' }
        if ($r.note) { $mark += '  (' + $r.note + ')' }
        $lines += ('{0,-30} {1,9} {2,9} {3,8}{4}' -f $r.name, ('' + $r.r1 + '/' + $max), $r2, $tt, $mark)
    }
    if ($leaders.Count -gt 1 -and $top -gt $baseOk) {
        $lines += ''
        $lines += ('Полный счёт первого круга у ' + $leaders.Count + ': ' + (($leaders | ForEach-Object { $_.name }) -join ', ') + '.')
        $lines += 'Официальный тест при равенстве называет лучшей первую попавшуюся - от запуска к запуску разную.'
        $lines += 'Здесь равных гоняли вторым кругом: страницы целиком, дважды.'
        if ($best.cur) { $lines += 'Текущая стратегия в числе лучших - оставлена как есть.' }
        else { $lines += 'Из лучших выбрана самая быстрая.' }
    }
    $lines | Out-File -LiteralPath $cfg.report -Encoding utf8

    if ($top -le $baseOk) {
        Restore-Previous
        Finish ('ОШИБКА: ни одна из ' + $rows.Count + ' стратегий не открыла ничего сверх того, что открыто без zapret (' +
                $baseOk + ' из ' + $max + '). Похоже, дело не в DPI.')
        return
    }

    Install-Zapret $best.plan.binpath $best.name
    $tail = ''
    if ($best.r2 -ge 0) { $tail = ', загрузка ' + $best.r2 + ' из ' + $max2 }
    Finish ('OK: выбрана ' + $best.name + ' (' + $best.r1 + ' из ' + $max + ' проверок' + $tail + ')')
} catch {
    Stop-Winws
    Restore-Previous
    Finish ('ОШИБКА: ' + $_.Exception.Message)
}
