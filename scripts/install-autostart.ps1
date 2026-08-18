# Ставит автозапуск бота при входе в Windows.
#
# Сначала пробуем планировщик задач — он умеет перезапускать при сбое.
# Если прав не хватило, кладём ярлык в автозагрузку: работает без
# администратора, но без автоперезапуска (его берёт на себя run-bot.ps1).

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root 'scripts\run-bot.ps1'
$taskName = 'OknoBot'

$arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""

function Install-AsTask {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero)

    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
        -Settings $settings -Description 'Бот записи «Окно Мастера»' -Force | Out-Null
    Write-Output "OK: задача планировщика '$taskName'"
}

function Install-AsShortcut {
    $startup = [Environment]::GetFolderPath('Startup')
    $lnk = Join-Path $startup 'OknoBot.lnk'

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($lnk)
    $shortcut.TargetPath = 'powershell.exe'
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $root
    $shortcut.WindowStyle = 7   # свёрнуто
    $shortcut.Description = 'Бот записи «Окно Мастера»'
    $shortcut.Save()
    Write-Output "OK: ярлык в автозагрузке — $lnk"
}

try {
    Install-AsTask
} catch {
    Write-Output "Планировщик недоступен ($($_.Exception.GetType().Name)), ставлю ярлык"
    Install-AsShortcut
}
