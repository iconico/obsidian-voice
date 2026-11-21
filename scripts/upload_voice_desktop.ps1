# Upload local audio to GCS and wait for Cloud Run to transcribe + git-push the vault note.
#
# Uses gcloud storage (no 32 MB Cloud Run limit). Relies on Eventarc trigger my-ingest-samsung-finalized.
# Do NOT call /process manually unless -ForceProcess and Eventarc is confirmed broken.
#
# Example:
#   .\scripts\upload_voice_desktop.ps1 -LocalPath "$env:USERPROFILE\Downloads\Dennis.m4a" -Title "Dennis"

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$LocalPath,

    [string]$Title = "",

    [string]$Date = (Get-Date -Format "yyyy-MM-dd"),

    [string]$VaultDir = $(if ($env:VAULT_PATH) { $env:VAULT_PATH } else { "" }),

    [string]$Bucket = $(if ($env:INGEST_BUCKET) { $env:INGEST_BUCKET } else { "" }),

    [string]$SourcePrefix = $(if ($env:SAMSUNG_INGEST_PREFIX) { "$($env:SAMSUNG_INGEST_PREFIX.TrimEnd('/'))/raw" } else { "sources/samsung/raw" }),

    [string]$GcpProject = $(if ($env:GCP_PROJECT) { $env:GCP_PROJECT } else { "" }),

    [string]$GcpAccount = $(if ($env:GCP_ACCOUNT) { $env:GCP_ACCOUNT } else { "" }),

    [string]$CloudRunService = $(if ($env:CLOUD_RUN_SERVICE) { $env:CLOUD_RUN_SERVICE } else { "my-ingest" }),

    [string]$CloudRunRegion = $(if ($env:CLOUD_RUN_REGION) { $env:CLOUD_RUN_REGION } else { "us-east1" }),

    [int]$WaitMinutes = 10,

    [int]$PollSeconds = 20,

    [switch]$NoPull,

    [switch]$ForceProcess
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($GcpProject)) {
    throw "Set -GcpProject or GCP_PROJECT in the environment / .env."
}
if ([string]::IsNullOrWhiteSpace($Bucket)) {
    throw "Set -Bucket or INGEST_BUCKET in the environment / .env."
}
if ([string]::IsNullOrWhiteSpace($VaultDir) -and -not $NoPull) {
    throw "Set -VaultDir or VAULT_PATH in the environment / .env (or pass -NoPull)."
}

$AllowedExtensions = @(".m4a", ".mp3", ".ogg", ".wav", ".webm")
$MinBytes = 50000

function Find-GcloudTool {
    param([string]$Name)
    $programFilesX86 = ${env:ProgramFiles(x86)}
    $candidates = @(
        "$env:ProgramFiles\Google\Cloud SDK\google-cloud-sdk\bin\$Name.cmd",
        "$programFilesX86\Google\Cloud SDK\google-cloud-sdk\bin\$Name.cmd"
    )
    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) {
            return $path
        }
    }
    throw "Could not find $Name.cmd. Install Google Cloud SDK or add it to PATH."
}

function ConvertTo-SafeBlobTitle {
    param([string]$Value)
    $clean = ($Value -replace "[^\w\s-]", "").Trim()
    $clean = ($clean -replace "\s+", "_")
    if ([string]::IsNullOrWhiteSpace($clean)) {
        throw "Title is empty after sanitization."
    }
    return $clean
}

function Get-CloudRunUrl {
    param([string]$Gcloud, [string]$Project, [string]$Service, [string]$Region)
    $url = & $Gcloud run services describe $Service `
        --region=$Region `
        --project=$Project `
        --format="value(status.url)" 2>$null
    if ([string]::IsNullOrWhiteSpace($url)) {
        throw "Could not resolve Cloud Run URL for $Service in $Region."
    }
    return $url.Trim()
}

function Test-RemoteNoteCommit {
    param(
        [string]$VaultDir,
        [string]$ExpectedNoteFilename
    )
    Push-Location -LiteralPath $VaultDir
    try {
        & git fetch origin main --quiet 2>$null | Out-Null
        $match = & git log origin/main --oneline -20 2>$null |
            Where-Object { $_ -match [regex]::Escape($ExpectedNoteFilename) }
        return [bool]$match
    }
    finally {
        Pop-Location
    }
}

$Gcloud = Find-GcloudTool -Name "gcloud"

$LocalFile = Resolve-Path -LiteralPath $LocalPath
if (-not (Test-Path -LiteralPath $LocalFile)) {
    throw "File not found: $LocalPath"
}

$Extension = [System.IO.Path]::GetExtension($LocalFile.Path).ToLowerInvariant()
if ($AllowedExtensions -notcontains $Extension) {
    throw "Unsupported extension '$Extension'. Allowed: $($AllowedExtensions -join ', ')"
}

$FileSize = (Get-Item -LiteralPath $LocalFile).Length
if ($FileSize -lt $MinBytes) {
    throw "File is only $FileSize bytes (minimum $MinBytes). Upload would be rejected as blob_too_small."
}

$ActiveAccount = (& $Gcloud auth list --filter=status:ACTIVE --format="value(account)" 2>$null | Select-Object -First 1).Trim()
if (-not [string]::IsNullOrWhiteSpace($GcpAccount) -and $ActiveAccount -ne $GcpAccount) {
    Write-Warning "Active gcloud account is '$ActiveAccount', expected '$GcpAccount'. Run: gcloud auth login --account=$GcpAccount"
}

$ActiveProject = (& $Gcloud config get-value project 2>$null).Trim()
if ($ActiveProject -ne $GcpProject) {
    Write-Warning "Active project is '$ActiveProject', expected '$GcpProject'. Run: gcloud config set project $GcpProject"
}

if ([string]::IsNullOrWhiteSpace($Title)) {
    $Title = [System.IO.Path]::GetFileNameWithoutExtension($LocalFile.Path)
}

$SafeTitle = ConvertTo-SafeBlobTitle -Value $Title
$BlobName = "${Date}_${SafeTitle}${Extension}"
$GcsUri = "gs://${Bucket}/${SourcePrefix}/${BlobName}"
$ExpectedNoteFilename = "$Date - Samsung - $($SafeTitle -replace '_', ' ').md"

Write-Host ""
Write-Host "Manual desktop upload -> server transcription"
Write-Host "  Local:    $LocalFile"
Write-Host "  Size:     $([math]::Round($FileSize / 1MB, 1)) MB"
Write-Host "  GCS:      $GcsUri"
Write-Host "  Note:     $ExpectedNoteFilename (inbox path comes from vault entities.yaml)"
Write-Host ""

Write-Host "Uploading with gcloud storage..."
& $Gcloud storage cp $LocalFile.Path $GcsUri
if ($LASTEXITCODE -ne 0) {
    throw "gcloud storage cp failed with exit code $LASTEXITCODE"
}
Write-Host "Upload complete."

if ($ForceProcess) {
    Write-Warning "ForceProcess: POSTing /process manually. Skip this when Eventarc is active to avoid duplicate commits."
    $ServiceUrl = Get-CloudRunUrl -Gcloud $Gcloud -Project $GcpProject -Service $CloudRunService -Region $CloudRunRegion
    $IdentityToken = & $Gcloud auth print-identity-token
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($IdentityToken)) {
        throw "gcloud auth print-identity-token failed. Sign in with an account that can invoke Cloud Run."
    }
    $Body = @{ bucket = $Bucket; name = "$SourcePrefix/$BlobName" } | ConvertTo-Json -Compress
    $Headers = @{ Authorization = "Bearer $IdentityToken" }
    try {
        $Response = Invoke-RestMethod -Method POST -Uri "$ServiceUrl/process" -ContentType "application/json" -Headers $Headers -Body $Body -TimeoutSec 600
        Write-Host "Process response: $($Response | ConvertTo-Json -Compress)"
    }
    catch {
        Write-Warning "Manual /process call failed or timed out. Eventarc may still be processing: $($_.Exception.Message)"
    }
}
else {
    Write-Host "Eventarc will trigger /process automatically. Not calling /process manually."
}

if ($NoPull) {
    Write-Host ""
    Write-Host "NoPull set. When ready:"
    Write-Host "  cd $VaultDir"
    Write-Host "  git fetch origin && git pull origin main"
    Write-Host "  Open the vault inbox folder from entities.yaml (inbox_path)."
    exit 0
}

if (-not (Test-Path -LiteralPath $VaultDir)) {
    throw "Vault directory not found: $VaultDir"
}

Write-Host ""
Write-Host "Waiting for server commit (up to $WaitMinutes min, polling every $PollSeconds s)..."
$Deadline = (Get-Date).AddMinutes($WaitMinutes)
$Found = $false

while ((Get-Date) -lt $Deadline) {
    if (Test-RemoteNoteCommit -VaultDir $VaultDir -ExpectedNoteFilename $ExpectedNoteFilename) {
        $Found = $true
        break
    }
    Start-Sleep -Seconds $PollSeconds
    Write-Host "  ... still processing ($(Get-Date -Format 'HH:mm:ss'))"
}

if (-not $Found) {
    Write-Warning "Timed out waiting for remote commit matching '$ExpectedNoteFilename'."
    Write-Host "Check Cloud Run logs or retry git pull later:"
    Write-Host "  gcloud logging read 'resource.labels.service_name=$CloudRunService' --project=$GcpProject --limit=20"
    exit 1
}

Write-Host "Remote commit found. Pulling vault..."
Push-Location -LiteralPath $VaultDir
try {
    & git pull origin main
    if ($LASTEXITCODE -ne 0) {
        throw "git pull failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}

Write-Host ""
Write-Host "Done. Look for '$ExpectedNoteFilename' under the inbox_path from entities.yaml."
