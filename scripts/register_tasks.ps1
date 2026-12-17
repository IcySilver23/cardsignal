# Register the CardSignal capture task with Windows Task Scheduler.
#
# Runs at user level: no administrator rights, no service install, no system-wide
# changes. One hourly trigger; the scheduler inside decides which jobs are due, so
# this survives reboots, sleep, and a machine that is off at the nominal time.
#
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/register_tasks.ps1
#
# Remove with:
#   Unregister-ScheduledTask -TaskName "CardSignal-Capture" -Confirm:$false
#
# Note: `schtasks /Create /TR "<path with spaces>"` silently splits the path at the
# first space, storing Command="C:\...\my" Arguments="games\...\run_due_jobs.cmd"
# and failing with 0x80070002. This script therefore uses Register-ScheduledTask
# with an explicit interpreter action, which handles quoting correctly.
#
# Both tasks use pythonw.exe (the windowless launcher): python.exe is a console
# program, so Task Scheduler opened a Command Prompt window on every run.

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptDir
$wrapper = Join-Path $scriptDir "run_due_jobs.cmd"
$taskName = "CardSignal-Capture"

if (-not (Test-Path $wrapper)) { throw "wrapper not found: $wrapper" }

$python = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) { throw "venv windowless interpreter not found: $python" }

Write-Host "Registering task '$taskName'"
Write-Host "  root  : $root"
Write-Host "  python: $python"

# Remove any previous (possibly malformed) definition first.
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "  replacing existing task definition"
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
}

# Call the interpreter directly. Going through `cmd.exe /c "<path with spaces>"`
# stored correctly but the task exited with 0xC000013A (terminated) and never
# reached the script, so the shell layer is removed from the path entirely.
$action = New-ScheduledTaskAction -Execute $python `
    -Argument "-m services.workers.scheduler --once" `
    -WorkingDirectory $root

$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Description "CardSignal AI hourly capture trigger (due-checked)" -Force | Out-Null

$task = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
Write-Host "`nStored action:"
$task.Actions | ForEach-Object { Write-Host ("  {0} {1}" -f $_.Execute, $_.Arguments) }
Write-Host "  working dir : $($task.Actions[0].WorkingDirectory)"
Write-Host "  state       : $($task.State)"
Write-Host "  next run    : $($info.NextRunTime)"

# Daily public-site snapshot publisher. It checks the scheduler ledger, builds
# site/data after the daily jobs finish, uploads the snapshot to a dated GitHub
# Release, and triggers the Pages workflow. Runs every 30 minutes so a late
# scheduler finish or a missed evening is caught safely; it exits quickly when
# the daily jobs are not done or today's snapshot is already published.
$publishName = "CardSignal-PublishSite"
$existingPublish = Get-ScheduledTask -TaskName $publishName -ErrorAction SilentlyContinue
if ($existingPublish) {
    Write-Host "`nReplacing existing task '$publishName'"
    Unregister-ScheduledTask -TaskName $publishName -Confirm:$false
}

$publishAction = New-ScheduledTaskAction -Execute $python `
    -Argument "scripts/publish_daily_site.py" `
    -WorkingDirectory $root
$publishTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) `
    -RepetitionInterval (New-TimeSpan -Minutes 30) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$publishSettings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName $publishName -Action $publishAction -Trigger $publishTrigger `
    -Settings $publishSettings -Description "CardSignal daily site snapshot build, GitHub Release upload and Pages deploy" -Force | Out-Null

$publishTask = Get-ScheduledTask -TaskName $publishName
$publishInfo = Get-ScheduledTaskInfo -TaskName $publishName
Write-Host "`nPublish task '$publishName':"
$publishTask.Actions | ForEach-Object { Write-Host ("  {0} {1}" -f $_.Execute, $_.Arguments) }
Write-Host "  working dir : $($publishTask.Actions[0].WorkingDirectory)"
Write-Host "  state       : $($publishTask.State)"
Write-Host "  next run    : $($publishInfo.NextRunTime)"
Write-Host "`nDone. Trigger now with: Start-ScheduledTask -TaskName $taskName or Start-ScheduledTask -TaskName $publishName"
