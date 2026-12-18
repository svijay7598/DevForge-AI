<#
.SYNOPSIS
    DevForge AI task runner — the native-Windows twin of the Makefile.
.EXAMPLE
    .\make.ps1 dev
    .\make.ps1 migration -m "add projects"
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Task = 'help',

    [Parameter(Position = 1, ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
$VenvBin = Join-Path $Root 'backend\.venv\Scripts'

function Invoke-Step {
    param([string]$Directory, [string]$Exe, [string[]]$Arguments)
    Push-Location (Join-Path $Root $Directory)
    try {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Exe exited with $LASTEXITCODE" }
    }
    finally { Pop-Location }
}

function Show-Help {
    Write-Host 'DevForge AI tasks:' -ForegroundColor Cyan
    @(
        @{ n = 'setup';            d = 'Install backend and frontend dependencies' }
        @{ n = 'check-tools';      d = 'Verify Node, uv and Docker meet requirements' }
        @{ n = 'dev';              d = 'Start the full stack in Docker' }
        @{ n = 'infra';            d = 'Start only Postgres and Redis' }
        @{ n = 'down';             d = 'Stop the stack' }
        @{ n = 'clean';            d = 'Stop the stack and delete volumes (DESTROYS DATA)' }
        @{ n = 'logs';             d = 'Tail logs from all services' }
        @{ n = 'ps';               d = 'Show service status' }
        @{ n = 'migrate';          d = 'Apply database migrations' }
        @{ n = 'migration';        d = 'Create a migration: make.ps1 migration -m "msg"' }
        @{ n = 'db-shell';         d = 'Open psql against the dev database' }
        @{ n = 'test';             d = 'Run every test suite' }
        @{ n = 'test-backend';     d = 'Backend unit tests' }
        @{ n = 'test-integration'; d = 'Backend integration tests (stack must run)' }
        @{ n = 'test-frontend';    d = 'Frontend unit tests' }
        @{ n = 'lint';             d = 'Lint and type-check everything' }
        @{ n = 'format';           d = 'Auto-format the backend' }
    ) | ForEach-Object { '{0,-18} {1}' -f $_.n, $_.d | Write-Host }
}

function Test-Tooling {
    $nodeCheck = @'
const [M,m]=process.versions.node.split(".").map(Number);
const ok=(M===22&&m>=22)||(M===24&&m>=15)||M>=26;
if(!ok){console.error("Node "+process.versions.node+" is too old; Angular 22 needs ^22.22.3 || ^24.15.0 || >=26");process.exit(1)}
console.log("node ok: "+process.versions.node);
'@
    node -e $nodeCheck
    if ($LASTEXITCODE -ne 0) { throw 'Node version check failed' }
    uv --version
    docker info --format 'docker ok: {{.ServerVersion}}'
}

switch ($Task) {
    'help' { Show-Help }
    'check-tools' { Test-Tooling }

    'setup' {
        Invoke-Step 'backend' 'uv' @('sync', '--extra', 'dev')
        Invoke-Step 'frontend' 'npm' @('install')
    }

    'dev' {
        Invoke-Step '.' 'docker' @('compose', 'up', '-d', '--build')
        Write-Host 'api  -> http://localhost:8000/docs'
        Write-Host 'web  -> http://localhost:4200'
    }
    'infra'    { Invoke-Step '.' 'docker' @('compose', 'up', '-d', 'postgres', 'redis') }
    'down'     { Invoke-Step '.' 'docker' @('compose', 'down') }
    'clean'    { Invoke-Step '.' 'docker' @('compose', 'down', '-v') }
    'logs'     { Invoke-Step '.' 'docker' @('compose', 'logs', '-f') }
    'ps'       { Invoke-Step '.' 'docker' @('compose', 'ps') }
    'db-shell' { Invoke-Step '.' 'docker' @('compose', 'exec', 'postgres', 'psql', '-U', 'devforge', '-d', 'devforge') }

    'migrate' { Invoke-Step 'backend' $Py @('-m', 'alembic', 'upgrade', 'head') }
    'migration' {
        $message = $null
        for ($i = 0; $i -lt $Rest.Count; $i++) {
            if ($Rest[$i] -in @('-m', '--message')) { $message = $Rest[$i + 1] }
        }
        if (-not $message) { throw 'Usage: .\make.ps1 migration -m "describe the change"' }
        Invoke-Step 'backend' $Py @('-m', 'alembic', 'revision', '--autogenerate', '-m', $message)
        Invoke-Step 'backend' (Join-Path $VenvBin 'ruff.exe') @('format', 'migrations/versions')
    }

    'test' {
        Invoke-Step 'backend' $Py @('-m', 'pytest', 'tests/unit', '-q')
        Invoke-Step 'frontend' 'npm' @('run', 'test:ci')
    }
    'test-backend'     { Invoke-Step 'backend' $Py @('-m', 'pytest', 'tests/unit', '-q') }
    'test-integration' { Invoke-Step 'backend' $Py @('-m', 'pytest', 'tests/integration', '-q') }
    'test-frontend'    { Invoke-Step 'frontend' 'npm' @('run', 'test:ci') }

    'lint' {
        Invoke-Step 'backend' (Join-Path $VenvBin 'ruff.exe') @('check', 'app', 'tests', 'migrations')
        Invoke-Step 'backend' (Join-Path $VenvBin 'ruff.exe') @('format', '--check', 'app', 'tests', 'migrations')
        Invoke-Step 'backend' (Join-Path $VenvBin 'lint-imports.exe') @('pyproject.toml')
        Invoke-Step 'backend' (Join-Path $VenvBin 'mypy.exe') @()
        Invoke-Step 'frontend' 'npm' @('run', 'typecheck')
        Invoke-Step 'frontend' 'npm' @('run', 'lint')
    }
    'format' {
        Invoke-Step 'backend' (Join-Path $VenvBin 'ruff.exe') @('check', '--fix', 'app', 'tests', 'migrations')
        Invoke-Step 'backend' (Join-Path $VenvBin 'ruff.exe') @('format', 'app', 'tests', 'migrations')
    }

    default {
        Write-Error "Unknown task '$Task'."
        Show-Help
        exit 1
    }
}
