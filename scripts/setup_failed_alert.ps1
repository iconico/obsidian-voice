<#
.SYNOPSIS
  Log-based metric + alert when a blob is moved to sources/samsung/failed/.

.PARAMETER Project
  GCP project ID. Defaults to GCP_PROJECT / GCP_PROJECT_ID env.

.PARAMETER NotificationChannel
  Optional Monitoring notification channel ID (email/SMS). If omitted, the policy still fires in the console.
#>
param(
    [string]$Project = $(if ($env:GCP_PROJECT) { $env:GCP_PROJECT } elseif ($env:GCP_PROJECT_ID) { $env:GCP_PROJECT_ID } else { "" }),
    [string]$NotificationChannel = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($Project)) {
    throw "Set -Project or GCP_PROJECT / GCP_PROJECT_ID."
}

Write-Host "Creating log metric ingest_failed_blobs in $Project"
& gcloud logging metrics create ingest_failed_blobs `
    --project=$Project `
    --description="Samsung ingest moved a blob to failed/" `
    --log-filter='resource.type="cloud_run_revision" AND (jsonPayload.message:"Moved failed blob" OR textPayload:"Moved failed blob")' `
    2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Metric may already exist; updating filter."
    & gcloud logging metrics update ingest_failed_blobs `
        --project=$Project `
        --log-filter='resource.type="cloud_run_revision" AND (jsonPayload.message:"Moved failed blob" OR textPayload:"Moved failed blob")'
}

$PolicyPath = Join-Path $env:TEMP "ingest-failed-alert.json"
$Channels = @()
if ($NotificationChannel) {
    $Channels = @("projects/$Project/notificationChannels/$NotificationChannel")
}

$Policy = @{
    displayName = "Samsung ingest failed/"
    documentation = @{
        content = "A recording was moved to gs://BUCKET/sources/samsung/failed/. Check Cloud Logging and the companion .error.txt object."
        mimeType = "text/markdown"
    }
    conditions = @(
        @{
            displayName = "failed/ move logged"
            conditionThreshold = @{
                filter = 'resource.type="cloud_run_revision" AND metric.type="logging.googleapis.com/user/ingest_failed_blobs"'
                comparison = "COMPARISON_GT"
                thresholdValue = 0
                duration = "0s"
                aggregations = @(
                    @{
                        alignmentPeriod = "60s"
                        perSeriesAligner = "ALIGN_DELTA"
                    }
                )
                trigger = @{ count = 1 }
            }
        }
    )
    combiner = "OR"
    enabled = $true
    notificationChannels = $Channels
} | ConvertTo-Json -Depth 8

Set-Content -Path $PolicyPath -Value $Policy -Encoding utf8
Write-Host "Creating alert policy from $PolicyPath"
& gcloud alpha monitoring policies create --project=$Project --policy-from-file=$PolicyPath
Write-Host "Done. Wire a notification channel later with: gcloud alpha monitoring policies update POLICY_ID --add-notification-channels=CHANNEL"
