<#
 Creer_Tache_METEO.ps1
 Crée (ou recrée) la tâche planifiée Windows qui lance METEO_LoadManager chaque jour à 10h00.

 RATTRAPAGE : l'option « StartWhenAvailable » = dans le planificateur, « Exécuter la tâche dès que possible
 après un démarrage manqué ». PC éteint à 10h00 -> la tâche part dès que le PC est allumé et ta session ouverte.
 Si plusieurs jours sont manqués, UNE seule exécution suffit : le chargeur repart de la dernière donnée définitive.

 Exécution : session ouverte uniquement (type « Interactive »), car security.ini est sur un partage réseau
 (\\192.168.1.51\...) : une tâche « même session fermée » n'aurait pas tes droits réseau.

 Usage (PowerShell, pas besoin d'être administrateur) :   .\Creer_Tache_METEO.ps1
 Tester tout de suite :   Start-ScheduledTask -TaskName 'METEO_LoadManager'
 Voir le dernier résultat : Get-ScheduledTaskInfo -TaskName 'METEO_LoadManager'   (LastTaskResult 0 = succès)
 Supprimer :              Unregister-ScheduledTask -TaskName 'METEO_LoadManager' -Confirm:$false
#>

# --- À ADAPTER si les chemins changent ---------------------------------------------------------
$Python   = 'D:\Emmanuel\OneDrive\DEV\Python\.venv\Scripts\python.exe'
$Script   = 'D:\Emmanuel\OneDrive\DEV\Python\projets\METEO_LoadManager\METEO_LoadManager.py'
$Heure    = '10:00'
$NomTache = 'METEO_LoadManager'
# ------------------------------------------------------------------------------------------------

foreach ($f in @($Python, $Script)) {
    if (-not (Test-Path -LiteralPath $f)) { Write-Error "Introuvable : $f"; exit 1 }
}

$action = New-ScheduledTaskAction -Execute $Python `
            -Argument ('"{0}"' -f $Script) `
            -WorkingDirectory (Split-Path -Parent $Script)

$declencheur = New-ScheduledTaskTrigger -Daily -At $Heure

$options = New-ScheduledTaskSettingsSet `
            -StartWhenAvailable `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10) `
            -MultipleInstances IgnoreNew

# Interactive = s'exécute dans ta session ouverte, avec tes droits (dont le partage réseau)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) `
            -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $NomTache -Action $action -Trigger $declencheur `
    -Settings $options -Principal $principal -Force `
    -Description 'Charge les temperatures horaires Open-Meteo dans DB_Meteo (rattrapage depuis la derniere donnee).' | Out-Null

Get-ScheduledTask -TaskName $NomTache | Format-List TaskName, State
Write-Host "Tâche '$NomTache' créée : tous les jours à $Heure, rattrapage activé."
