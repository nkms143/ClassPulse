<#
.SYNOPSIS
    Automated Aiven PostgreSQL pg_dump backup script with 30-day retention.
.DESCRIPTION
    Reads DATABASE_URL from the environment or backend/.env, normalizes it for libpq/pg_dump
    with sslmode=require, writes a custom-format (.dump) backup to backups/, and prunes
    backup files older than 30 days.
#>

$ErrorActionPreference = "Stop"

$BackendDir = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $BackendDir
$ProdEnvFile = Join-Path $BackendDir ".env.production"
$DefaultEnvFile = Join-Path $BackendDir ".env"
$EnvFile = IF (Test-Path $ProdEnvFile) { $ProdEnvFile } ELSE { $DefaultEnvFile }
$BackupDir = Join-Path $RepoRoot "backups"

$DatabaseUrl = $env:DATABASE_URL
if ([string]::IsNullOrWhiteSpace($DatabaseUrl) -and (Test-Path $EnvFile)) {
    foreach ($line in Get-Content -Path $EnvFile) {
        if ($line -match '^\s*DATABASE_URL\s*=\s*(.+?)\s*$') {
            $DatabaseUrl = $Matches[1].Trim('"').Trim("'")
            break
        }
    }
}

if ([string]::IsNullOrWhiteSpace($DatabaseUrl)) {
    Write-Error "DATABASE_URL not found in environment or $EnvFile"
    exit 1
}

# Normalize SQLAlchemy driver prefixes and ensure sslmode=require for pg_dump (libpq)
$PgUrl = $DatabaseUrl -replace '^postgresql\+(asyncpg|psycopg)://', 'postgresql://'
$PgUrl = $PgUrl -replace '([?&])ssl=require\b', '$1sslmode=require'
if ($PgUrl -notmatch '[?&]sslmode=') {
    $sep = if ($PgUrl -match '\?') { '&' } else { '?' }
    $PgUrl = "${PgUrl}${sep}sslmode=require"
}

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
}

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupFile = Join-Path $BackupDir "classpulse_${Timestamp}.dump"

Write-Host "Starting Aiven PostgreSQL backup -> $BackupFile"
& pg_dump --format=custom --no-owner --no-acl --dbname="$PgUrl" --file="$BackupFile"

if ($LASTEXITCODE -ne 0) {
    if (Test-Path $BackupFile) {
        Remove-Item -Path $BackupFile -Force -ErrorAction SilentlyContinue
    }
    Write-Error "pg_dump failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

# Prune backups older than 30 days
$Cutoff = (Get-Date).AddDays(-30)
Get-ChildItem -Path $BackupDir -Filter "*.dump" -File |
Where-Object { $_.LastWriteTime -lt $Cutoff } |
ForEach-Object {
    Write-Host "Pruning old backup: $($_.Name)"
    Remove-Item -Path $_.FullName -Force
}

Write-Host "Backup completed successfully: $BackupFile"
