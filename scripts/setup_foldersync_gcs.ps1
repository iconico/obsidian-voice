# One-time GCP setup for FolderSync phone uploads to gs://my-ingest.
# Creates HMAC keys for my-ingest SA and grants objectCreator on the bucket.
#
# Run: .\scripts\setup_foldersync_gcs.ps1
# Requires: gcloud auth login --account=your-email@example.com

param(
    [string]$Project = "your-project-id",
    [string]$Bucket = "my-ingest",
    [string]$ServiceAccount = "my-ingest@your-project-id.iam.gserviceaccount.com",
    [switch]$SkipHmacCreate
)

$ErrorActionPreference = "Stop"

Write-Host "Project: $Project"
Write-Host "Bucket:  gs://$Bucket"
Write-Host "SA:      $ServiceAccount"
Write-Host ""

Write-Host "Granting roles/storage.objectCreator on gs://$Bucket ..."
gcloud storage buckets add-iam-policy-binding "gs://$Bucket" `
    --project=$Project `
    --member="serviceAccount:$ServiceAccount" `
    --role="roles/storage.objectCreator" `
    2>$null | Out-Null
Write-Host "  (OK if binding already exists)"

if (-not $SkipHmacCreate) {
    Write-Host ""
    Write-Host "Creating HMAC key (save accessId + secret — secret shown once) ..."
    $json = gcloud storage hmac create $ServiceAccount --project=$Project --format=json | ConvertFrom-Json
    $accessId = $json.metadata.accessId
    $secret = $json.secret

    $envFile = Join-Path (Split-Path $PSScriptRoot -Parent) ".env.foldersync"
    @"
# FolderSync GCS credentials (gitignored). Enter on phone only — do not commit.
FOLDERSYNC_GCS_ACCESS_KEY=$accessId
FOLDERSYNC_GCS_SECRET=$secret
FOLDERSYNC_GCS_BUCKET=$Bucket
FOLDERSYNC_GCS_REMOTE_PREFIX=sources/samsung/raw
"@ | Set-Content -Path $envFile -Encoding utf8

    Write-Host ""
    Write-Host "Saved to $envFile"
    Write-Host "Access key: $accessId"
    Write-Host "Secret:     (in .env.foldersync only)"
}

Write-Host ""
Write-Host "Phone setup: see docs/foldersync-setup.md"
Write-Host "  Bucket name: $Bucket  (no gs:// prefix)"
Write-Host "  Remote path: sources/samsung/raw"
