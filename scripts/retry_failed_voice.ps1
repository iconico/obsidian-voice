<#
.SYNOPSIS
  Move a Samsung recording from sources/samsung/failed/ back to raw/ so Eventarc retries it.

.DESCRIPTION
  Content rejections and processing errors land audio in failed/ as
  YYYYMMDD_HHMMSS_<original filename>. This script strips that prefix and
  moves the object back to raw/. A new object in raw/ fires Eventarc.
  The pipeline does not mark these blobs seen, so the retry is processed.

.PARAMETER Name
  Substring of the failed object name. Required when failed/ has more than one audio file.

.PARAMETER List
  Print matching audio objects and exit.

.PARAMETER DryRun
  Print the move without performing it.

.EXAMPLE
  .\scripts\retry_failed_voice.ps1 -List

.EXAMPLE
  .\scripts\retry_failed_voice.ps1 -Name "Acme"
#>
[CmdletBinding()]
param(
    [string]$Name = "",

    [string]$Bucket = $(if ($env:INGEST_BUCKET) { $env:INGEST_BUCKET } else { "" }),

    [string]$GcpProject = $(if ($env:GCP_PROJECT) { $env:GCP_PROJECT } else { "" }),

    [string]$SourcePrefix = $(if ($env:SAMSUNG_INGEST_PREFIX) { $env:SAMSUNG_INGEST_PREFIX.TrimEnd('/') } else { "sources/samsung" }),

    [string]$CloudRunService = $(if ($env:CLOUD_RUN_SERVICE) { $env:CLOUD_RUN_SERVICE } else { "my-ingest" }),

    [switch]$List,

    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

if ([string]::IsNullOrWhiteSpace($Bucket)) {
    throw "Set -Bucket or INGEST_BUCKET."
}

$AudioExtensions = @(".m4a", ".mp3", ".ogg", ".wav", ".webm")

function Find-GcloudTool {
    $candidates = @(
        "$env:ProgramFiles\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
        "$env:ProgramFiles(x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
    )
    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) {
            return $path
        }
    }
    $onPath = Get-Command gcloud -ErrorAction SilentlyContinue
    if ($onPath) {
        return $onPath.Source
    }
    throw "Could not find gcloud. Install Google Cloud SDK or add it to PATH."
}

function Get-OriginalRawName {
    param([string]$FailedFileName)
    if ($FailedFileName -match '^\d{8}_\d{6}_(.+)$') {
        return $Matches[1]
    }
    throw "Failed object '$FailedFileName' is missing the YYYYMMDD_HHMMSS_ prefix from _move_to_failed."
}

$Gcloud = Find-GcloudTool
$FailedPrefix = "gs://$Bucket/$SourcePrefix/failed/"
$RawPrefix = "gs://$Bucket/$SourcePrefix/raw/"

Write-Host "Listing $FailedPrefix"
$Listed = & $Gcloud storage ls $FailedPrefix 2>$null
if ($LASTEXITCODE -ne 0 -or -not $Listed) {
    Write-Host "No objects under $FailedPrefix"
    exit 0
}

$Audio = @($Listed | Where-Object {
    $line = "$_".Trim()
    if (-not $line.StartsWith("gs://")) { return $false }
    $ext = [System.IO.Path]::GetExtension($line).ToLowerInvariant()
    $AudioExtensions -contains $ext
})

if (-not [string]::IsNullOrWhiteSpace($Name)) {
    $Audio = @($Audio | Where-Object { $_ -like "*$Name*" })
}

if ($Audio.Count -eq 0) {
    Write-Host "No audio in failed/ matched$(if ($Name) { " '$Name'" })."
    exit 2
}

if ($List -or ($Audio.Count -gt 1 -and [string]::IsNullOrWhiteSpace($Name))) {
    Write-Host "Audio in failed/:"
    $Audio | ForEach-Object { Write-Host "  $_" }
    if (-not $List) {
        Write-Host "Pass -Name with a substring to choose one."
        exit 2
    }
    exit 0
}

if ($Audio.Count -gt 1) {
    Write-Host "Multiple matches:"
    $Audio | ForEach-Object { Write-Host "  $_" }
    Write-Host "Pass a more specific -Name."
    exit 2
}

$SourceUri = "$($Audio[0])".Trim()
$FailedName = [System.IO.Path]::GetFileName($SourceUri)
$RawName = Get-OriginalRawName -FailedFileName $FailedName
$DestUri = "$RawPrefix$RawName"

Write-Host "Retry"
Write-Host "  From: $SourceUri"
Write-Host "  To:   $DestUri"

$Existing = & $Gcloud storage ls $DestUri 2>$null
if ($LASTEXITCODE -eq 0 -and $Existing) {
    throw "Destination already exists: $DestUri. Remove it before retrying."
}

if ($DryRun) {
    Write-Host "DryRun set. No move performed."
    exit 0
}

& $Gcloud storage mv $SourceUri $DestUri
if ($LASTEXITCODE -ne 0) {
    throw "gcloud storage mv failed with exit code $LASTEXITCODE"
}

Write-Host "Moved. Eventarc will process $DestUri."
if (-not [string]::IsNullOrWhiteSpace($GcpProject)) {
    Write-Host "Logs: gcloud logging read `"resource.labels.service_name=$CloudRunService`" --project=$GcpProject --limit=20"
}
