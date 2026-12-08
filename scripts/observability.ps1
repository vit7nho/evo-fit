<#
.SYNOPSIS
  Observabilidade local (ADR-071): Prometheus lendo a API e Grafana com o painel do EvoFit.
.DESCRIPTION
  -Install baixa o Prometheus e o Grafana dos sites oficiais, confere o SHA-256 publicado
  por eles e descompacta em %USERPROFILE%\.evofit\tools (fora do repositório).
  Sem -Install, inicia os dois em janelas próprias, ouvindo só em 127.0.0.1:
    Prometheus  http://127.0.0.1:9090   (lê http://127.0.0.1:8000/metrics a cada 5 s)
    Grafana     http://127.0.0.1:3001   (painel "EvoFit — API e assistente de IA")
  O Grafana abre sem login, só para leitura. A API precisa estar rodando (scripts/dev-api.ps1).
.EXAMPLE
  .\scripts\observability.ps1 -Install   # uma vez
  .\scripts\observability.ps1            # inicia
  .\scripts\observability.ps1 -Stop      # encerra os dois
#>
param(
    [switch]$Install,
    [switch]$Stop,
    [string]$ToolsDir = (Join-Path $env:USERPROFILE '.evofit\tools'),
    [string]$PrometheusVersion = '3.16.0',
    [string]$GrafanaVersion = '13.4.0',
    [int]$GrafanaPort = 3001
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Infra = Join-Path $Root 'infra\observability'
$PromDir = Join-Path $ToolsDir "prometheus-$PrometheusVersion.windows-amd64"
$GrafDir = Join-Path $ToolsDir "grafana-$GrafanaVersion"

# O PowerShell 5.1 devolve arquivos .txt/.sha256 como bytes: converte para texto.
function Get-Text([string]$Url) {
    $content = (Invoke-WebRequest -Uri $Url -UseBasicParsing).Content
    if ($content -is [byte[]]) { $content = [Text.Encoding]::UTF8.GetString($content) }
    return $content
}

function Get-Verified([string]$Url, [string]$Expected, [string]$Target) {
    if (-not (Test-Path $Target)) {
        Write-Host "Baixando $Url"
        Invoke-WebRequest -Uri $Url -OutFile $Target -UseBasicParsing
    }
    $actual = (Get-FileHash -Algorithm SHA256 $Target).Hash.ToLowerInvariant()
    if ($actual -ne $Expected.ToLowerInvariant()) {
        Remove-Item $Target
        throw "SHA-256 diferente do publicado para $(Split-Path -Leaf $Target). Arquivo apagado."
    }
    Write-Host "SHA-256 conferido: $(Split-Path -Leaf $Target)" -ForegroundColor Green
}

if ($Install) {
    New-Item -ItemType Directory -Force $ToolsDir | Out-Null

    $promZip = "prometheus-$PrometheusVersion.windows-amd64.zip"
    $promBase = "https://github.com/prometheus/prometheus/releases/download/v$PrometheusVersion"
    $sums = Get-Text "$promBase/sha256sums.txt"
    $promHash = ($sums -split "`n" | ForEach-Object { $_.Trim() } |
        Where-Object { $_ -match ('\s' + [regex]::Escape($promZip) + '$') } |
        Select-Object -First 1) -split '\s+' | Select-Object -First 1
    if (-not $promHash) { throw "Sem o SHA-256 de $promZip em sha256sums.txt." }
    Get-Verified "$promBase/$promZip" $promHash (Join-Path $ToolsDir $promZip)
    if (-not (Test-Path $PromDir)) { Expand-Archive (Join-Path $ToolsDir $promZip) $ToolsDir }

    $grafZip = "grafana-$GrafanaVersion.windows-amd64.zip"
    $grafUrl = "https://dl.grafana.com/oss/release/$grafZip"
    $grafHash = ((Get-Text "$grafUrl.sha256").Trim() -split '\s+')[0]
    Get-Verified $grafUrl $grafHash (Join-Path $ToolsDir $grafZip)
    if (-not (Test-Path $GrafDir)) {
        $tmp = Join-Path $ToolsDir 'grafana-extract'
        Expand-Archive (Join-Path $ToolsDir $grafZip) $tmp
        Move-Item (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName $GrafDir
        Remove-Item $tmp
    }
    Write-Host "Instalado em $ToolsDir. Rode .\scripts\observability.ps1 para iniciar." -ForegroundColor Green
    return
}

if ($Stop) {
    Get-Process prometheus, grafana, grafana-server -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -like "$ToolsDir*" } | Stop-Process
    Write-Host 'Prometheus e Grafana encerrados.'
    return
}

if (-not (Test-Path (Join-Path $PromDir 'prometheus.exe'))) { throw 'Rode antes: .\scripts\observability.ps1 -Install' }
$grafExe = Join-Path $GrafDir 'bin\grafana.exe'
if (-not (Test-Path $grafExe)) { throw 'Rode antes: .\scripts\observability.ps1 -Install' }

function Test-Running([string]$Name) {
    $running = Get-Process $Name -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$ToolsDir*" }
    if ($running) { Write-Host "$Name já está rodando (PID $($running[0].Id))." -ForegroundColor Yellow }
    return [bool]$running
}

$promData = Join-Path $ToolsDir 'prometheus-data'
if (-not (Test-Running 'prometheus')) {
Start-Process -FilePath (Join-Path $PromDir 'prometheus.exe') -WorkingDirectory $PromDir -ArgumentList @(
    "--config.file=`"$(Join-Path $Infra 'prometheus.yml')`"",
    "--storage.tsdb.path=`"$promData`"",
    '--storage.tsdb.retention.time=15d',
    '--web.listen-address=127.0.0.1:9090'
)
}

# Configuração do Grafana por variáveis de ambiente (herdadas pelo processo filho).
$env:PROMETHEUS_URL = 'http://127.0.0.1:9090'
$env:EVOFIT_DASHBOARDS_DIR = Join-Path $Infra 'grafana\dashboards'
$env:GF_PATHS_PROVISIONING = Join-Path $Infra 'grafana\provisioning'
$env:GF_PATHS_DATA = Join-Path $ToolsDir 'grafana-data'
$env:GF_PATHS_LOGS = Join-Path $ToolsDir 'grafana-logs'
# O Grafana não cria a pasta de dados: sem ela, fecha ao abrir o banco interno.
New-Item -ItemType Directory -Force $env:GF_PATHS_DATA, $env:GF_PATHS_LOGS | Out-Null
$env:GF_SERVER_HTTP_ADDR = '127.0.0.1'
$env:GF_SERVER_HTTP_PORT = "$GrafanaPort"
$env:GF_AUTH_ANONYMOUS_ENABLED = 'true'
$env:GF_AUTH_ANONYMOUS_ORG_ROLE = 'Viewer'
$env:GF_ANALYTICS_REPORTING_ENABLED = 'false'
$env:GF_ANALYTICS_CHECK_FOR_UPDATES = 'false'
$env:GF_NEWS_NEWS_FEED_ENABLED = 'false'
$env:GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH = Join-Path $env:EVOFIT_DASHBOARDS_DIR 'evofit-api.json'
if (-not (Test-Running 'grafana')) {
    Start-Process -FilePath $grafExe -WorkingDirectory $GrafDir -ArgumentList @('server', "--homepath=`"$GrafDir`"")
}

Write-Host 'Prometheus: http://127.0.0.1:9090/targets' -ForegroundColor Cyan
Write-Host "Grafana:    http://127.0.0.1:$GrafanaPort (painel do EvoFit na página inicial)" -ForegroundColor Cyan
