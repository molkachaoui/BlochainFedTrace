# Installation de l'environnement sous Windows (PowerShell), depuis la racine du dépôt.
# Usage : .\setup.ps1 -All                      -> tout le projet (recommandé)
#         .\setup.ps1                           -> dépendances communes seulement
#         .\setup.ps1 -Module federated_learning | traceability
param([string]$Module = "", [switch]$All)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) {
    # Le projet demande Python 3.11 (PyTorch n'existe pas encore pour les versions trop récentes).
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher -and (& py -3.11 --version 2>$null)) { & py -3.11 -m venv .venv }
    elseif ((python --version 2>&1) -match "3\.11") { python -m venv .venv }
    else { Write-Host "Python 3.11 introuvable : installez-le depuis python.org puis relancez." -ForegroundColor Red; exit 1 }
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements-common.txt
if ($All) {
    & $py -m pip install -r federated_learning\requirements.txt -r traceability\requirements.txt
} elseif ($Module -ne "") {
    & $py -m pip install -r "$Module\requirements.txt"
}
Write-Host "Environnement prêt. Activez-le avec .\.venv\Scripts\Activate.ps1 puis lancez : pytest" -ForegroundColor Green
