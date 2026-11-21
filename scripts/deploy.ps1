<#
.SYNOPSIS
  Lint (non-blocking), test, and deploy via Cloud Build.

.DESCRIPTION
  Single entrypoint for local and GitHub Actions.
  Ruff issues are printed but do not fail the run.
  Pytest failures abort before deploy.

.PARAMETER SkipDeploy
  Lint and test only (PRs, local verify).

.PARAMETER SkipTests
  Skip pytest (use after verify already passed in the same workflow).
#>
param(
    [switch]$SkipDeploy,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$EnvFile = Join-Path $Root ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*([^#=]+)=(.*)$') {
            $name = $matches[1].Trim()
            $value = $matches[2].Trim().Trim('"')
            if (-not [string]::IsNullOrEmpty($name) -and -not (Test-Path "Env:$name")) {
                Set-Item -Path "Env:$name" -Value $value
            }
        }
    }
}

Write-Host "== Ruff (warnings only) =="
& python -m ruff check .
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Ruff reported issues. Deploy continues."
}

if (-not $SkipTests) {
    Write-Host "== Pytest =="
    & python -m pytest
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

if ($SkipDeploy) {
    Write-Host "Skipping Cloud Build."
    exit 0
}

$GcpProject = if ($env:GCP_PROJECT) { $env:GCP_PROJECT } else { $env:GCP_PROJECT_ID }
if (-not $GcpProject) {
    Write-Error "Set GCP_PROJECT or GCP_PROJECT_ID before deploying."
    exit 1
}

$ServiceAccount = $env:GCP_SERVICE_ACCOUNT
$IngestBucket = $env:INGEST_BUCKET
$VaultRag = $env:VAULT_RAG_GCS_BUCKET
$VaultRagStore = $env:VAULT_RAG_DATA_STORE
$VaultRagLocation = $env:VAULT_RAG_LOCATION
$ProjectNumber = $env:GCP_PROJECT_NUMBER
$VaultGit = $env:VAULT_GIT_URL
$GitEmail = $env:GIT_USER_EMAIL
$GitName = $env:GIT_USER_NAME
$SpeakerResolve = $env:SPEAKER_RESOLVE_ENABLED
$Sha = if ($env:GITHUB_SHA) { $env:GITHUB_SHA } else { "local" }
$ShortSha = if ($Sha.Length -ge 7) { $Sha.Substring(0, 7) } else { $Sha }

$Subs = @(
    "COMMIT_SHA=v$Sha",
    "_SHORT_SHA=$ShortSha",
    "_GCP_PROJECT_ID=$GcpProject"
)
if ($ServiceAccount) {
    $Subs += "_SERVICE_ACCOUNT=$ServiceAccount"
    $Subs += "_BUILD_SERVICE_ACCOUNT=projects/$GcpProject/serviceAccounts/$ServiceAccount"
}
if ($GitEmail) { $Subs += "_GIT_USER_EMAIL=$GitEmail" }
if ($GitName) { $Subs += "_GIT_USER_NAME=$GitName" }
if ($IngestBucket) {
    $Subs += "_INGEST_BUCKET=$IngestBucket"
    $Subs += "_REPOSITORY=$IngestBucket"
    $Subs += "_IMAGE_NAME=$IngestBucket"
    $Subs += "_SERVICE_NAME=$IngestBucket"
}
if ($VaultRag) { $Subs += "_VAULT_RAG_GCS_BUCKET=$VaultRag" }
if ($VaultRagStore) { $Subs += "_VAULT_RAG_DATA_STORE=$VaultRagStore" }
if ($VaultRagLocation) { $Subs += "_VAULT_RAG_LOCATION=$VaultRagLocation" }
if ($ProjectNumber) { $Subs += "_GCP_PROJECT_NUMBER=$ProjectNumber" }
if ($VaultGit) { $Subs += "_VAULT_GIT_URL=$VaultGit" }
if ($SpeakerResolve) { $Subs += "_SPEAKER_RESOLVE_ENABLED=$SpeakerResolve" }

$SubString = $Subs -join ","

Write-Host "== Cloud Build =="
& gcloud builds submit . --config=cloudbuild.yaml --substitutions=$SubString
exit $LASTEXITCODE
