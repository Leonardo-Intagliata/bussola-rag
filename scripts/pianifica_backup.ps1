# scripts/pianifica_backup.ps1
# Pianifica "scripts/backup.py giornaliero" con l'Utilita' di pianificazione di Windows (Fase 6.5).
# Uso (Git Bash, dalla radice del repository):
#   powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1              # alle 21:00
#   powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1 -Ora 13:30
#   powershell.exe -ExecutionPolicy Bypass -File scripts/pianifica_backup.ps1 -Rimuovi
# Gira con l'utente corrente, solo a sessione aperta e senza privilegi di amministratore. Se all'ora
# prevista il PC e' spento parte appena possibile. Servono Docker Desktop e postgres accesi:
# altrimenti l'errore finisce in backup.log, nella cartella dei backup.
# Solo caratteri ASCII: Windows PowerShell 5.1 legge male gli accenti nei file senza BOM.
param(
    [string]$Ora = "21:00",
    [switch]$Rimuovi
)
$ErrorActionPreference = "Stop"
$Nome = "Bussola - backup giornaliero"

if ($Rimuovi) {
    Unregister-ScheduledTask -TaskName $Nome -Confirm:$false
    Write-Host "Attivita' rimossa: $Nome"
    exit 0
}

$Radice = Split-Path -Parent $PSScriptRoot
# pythonw.exe: come python.exe ma senza aprire una finestra
$Python = Join-Path $Radice ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Python)) {
    Write-Error "Manca $Python : lancia prima 'uv sync'"
}

$Azione = New-ScheduledTaskAction -Execute $Python -Argument "scripts\backup.py giornaliero" -WorkingDirectory $Radice
$Quando = New-ScheduledTaskTrigger -Daily -At $Ora
# Di default un'attivita' non parte (e si interrompe) con il portatile a batteria
$Opzioni = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName $Nome -Action $Azione -Trigger $Quando -Settings $Opzioni -Description "Conservazione dell'audit, backup del database e prova di ripristino di Bussola" -Force | Out-Null

$Prossima = (Get-ScheduledTaskInfo -TaskName $Nome).NextRunTime
Write-Host "Attivita' pianificata: $Nome, ogni giorno alle $Ora (prossima esecuzione: $Prossima)"
