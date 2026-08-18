# Присмотр за ботом: поднимает базу, ждёт её готовности и перезапускает
# бота, если тот упал. Запускается автоматически при входе в Windows.
#
# Логи: logs\bot.log — туда же уходят ошибки.

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$env:PYTHONUTF8 = '1'
$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory $logDir | Out-Null }
$log = Join-Path $logDir 'bot.log'

function Write-Log([string]$message) {
    $line = "$([DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'))  $message"
    Add-Content -Path $log -Value $line -Encoding utf8
}

# Лог не должен расти бесконечно.
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 20MB)) {
    Move-Item $log "$log.old" -Force
}

Write-Log '=== запуск ==='

# 1. Дожидаемся Docker. После входа в Windows он поднимается не сразу.
$dockerReady = $false
for ($i = 0; $i -lt 60; $i++) {
    docker info 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { $dockerReady = $true; break }
    Start-Sleep -Seconds 10
}
if (-not $dockerReady) {
    Write-Log 'Docker не поднялся за 10 минут — выходим, задача перезапустит'
    exit 1
}
Write-Log 'Docker готов'

# 2. Поднимаем базу. Если контейнер уже работает, команда ничего не делает.
docker compose up -d db 2>&1 | Out-Null
Write-Log 'база запущена'

# 3. Ждём, пока PostgreSQL начнёт принимать подключения.
for ($i = 0; $i -lt 30; $i++) {
    docker compose exec -T db pg_isready -U okno 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 2
}
Write-Log 'база принимает подключения'

# 4. Накатываем миграции — после обновления кода схема должна совпасть.
& "$root\.venv\Scripts\alembic.exe" upgrade head 2>&1 | Out-File -Append $log -Encoding utf8

# 5. Бот под присмотром: упал — поднимаем снова.
while ($true) {
    Write-Log 'старт бота'
    & "$root\.venv\Scripts\python.exe" -m app.bot 2>&1 | Out-File -Append $log -Encoding utf8
    Write-Log "бот остановился (код $LASTEXITCODE), перезапуск через 15 секунд"
    Start-Sleep -Seconds 15
}
