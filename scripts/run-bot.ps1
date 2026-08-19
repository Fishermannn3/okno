# Один заход: поднять базу, накатить миграции, запустить бота и выйти
# вместе с ним.
#
# Своего цикла перезапуска здесь намеренно нет. Он был и подвёл: скрипт
# завис в конвейере после гибели python, бот не поднимался, а снаружи всё
# выглядело живым. Перезапуск теперь на планировщике — он проверяет
# каждые 5 минут и не умеет зависать. Второй экземпляр отсекается замком
# в базе, так что лишнего бота не будет.

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$env:PYTHONUTF8 = '1'

$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory $logDir | Out-Null }
$log = Join-Path $logDir 'bot.log'

function Write-Log([string]$message) {
    "$([DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'))  $message" |
        Add-Content -Path $log -Encoding utf8
}

# Лог не должен расти бесконечно.
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 20MB)) {
    Move-Item $log "$log.old" -Force
}

Write-Log '=== заход ==='

# 1. Docker. После холодного старта Windows он раскачивается долго —
#    ждём до 12 минут. Раньше ждали 2.5 и сгорали две попытки подряд:
#    бот появлялся только через семь минут после включения компьютера.
$ready = $false
for ($i = 0; $i -lt 144; $i++) {
    docker info 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
    if ($i % 12 -eq 0) { Write-Log "жду Docker, прошло $([int]($i * 5 / 60)) мин" }
    Start-Sleep -Seconds 5
}
if (-not $ready) {
    Write-Log 'Docker не поднялся за 12 минут — выходим, планировщик повторит'
    exit 1
}

# 2. База. Если контейнер уже работает, команда ничего не делает.
docker compose up -d db 2>&1 | Out-Null
for ($i = 0; $i -lt 30; $i++) {
    docker compose exec -T db pg_isready -U okno 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 2
}
Write-Log 'база готова'

# 3. Миграции. Вывод собираем строкой: конвейер с нативной командой
#    засорял лог обёртками PowerShell вокруг обычных сообщений.
$migrations = & "$root\.venv\Scripts\alembic.exe" upgrade head 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-Log "миграции не накатились: $migrations"
    exit 1
}

# 4. Бот. Работаем, пока работает он; выход отдаём планировщику.
Write-Log 'старт бота'
& "$root\.venv\Scripts\python.exe" -m app.bot *>&1 | Add-Content -Path $log -Encoding utf8
Write-Log "бот завершился, код $LASTEXITCODE"
