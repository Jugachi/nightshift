# OPTIONAL - starts nightshift hidden at Windows logon via Task Scheduler (current user, no admin).
# Not needed for testing; just run start.bat instead.
#   Install:   powershell -ExecutionPolicy Bypass -File deploy\windows\install-autostart.ps1
#   Remove:    Unregister-ScheduledTask -TaskName nightshift -Confirm:$false
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\pythonw.exe" -Argument "-m nightshift serve" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName "nightshift" -Action $action -Trigger $trigger -Settings $settings -Description "nightshift YouTube automation" -Force
Write-Host "Installed. Dashboard: http://127.0.0.1:8765"
