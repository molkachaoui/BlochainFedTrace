# Démo FedTrace en une commande (PowerShell, à la racine du projet) :
#   .\lancer_demo.ps1
# 1. vérifie Docker ; 2. démarre le réseau Fabric s'il ne tourne pas (WSL Ubuntu) ;
# 3. lance la passerelle Node.js ; 4. ouvre le dashboard sur http://localhost:8050
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

docker version --format "{{.Server.Version}}" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker n'est pas démarré : lancez Docker Desktop puis relancez ce script." -ForegroundColor Red
    exit 1
}

$peers = docker ps --format "{{.Names}}" | Select-String "peer0.org"
if (@($peers).Count -lt 3) {
    Write-Host "Démarrage du réseau Fabric (3 cliniques), environ 3 à 5 minutes..." -ForegroundColor Cyan
    $wslDir = "/mnt/" + ($root.Substring(0,1).ToLower()) + ($root.Substring(2) -replace "\\", "/") + "/blockchain/fabric"
    wsl -d Ubuntu -- bash -c "cd '$wslDir' && bash fedtrace_network.sh up"
} else {
    Write-Host "Réseau Fabric déjà démarré." -ForegroundColor Green
}

$user = (wsl -d Ubuntu -- whoami | Select-Object -Last 1).Trim()
$env:FABRIC_TEST_NETWORK = "\\wsl.localhost\Ubuntu\home\$user\fabric\fabric-samples\test-network"
if (-not (Test-Path "$root\blockchain\gateway\node_modules")) {
    Write-Host "Installation de la passerelle (npm install, une seule fois)..." -ForegroundColor Cyan
    Push-Location "$root\blockchain\gateway"; npm install; Pop-Location
}
$gatewayUp = $false
try { $gatewayUp = (Invoke-RestMethod http://localhost:3000/health -TimeoutSec 2).status -eq "ok" } catch {}
if (-not $gatewayUp) {
    Write-Host "Démarrage de la passerelle Fabric (nouvelle fenêtre)..." -ForegroundColor Cyan
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$env:FABRIC_TEST_NETWORK='$($env:FABRIC_TEST_NETWORK)'; node '$root\blockchain\gateway\server.js'"
    Start-Sleep -Seconds 3
}

Write-Host "Ouverture du dashboard : http://localhost:8050" -ForegroundColor Green
& "$root\.venv\Scripts\python.exe" -m dashboard
