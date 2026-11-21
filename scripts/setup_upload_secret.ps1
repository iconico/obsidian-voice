# Create upload-api-key in Secret Manager for optional desktop /upload-url.
# Run once from repo root (requires gcloud auth for your-project-id).

param(
    [string]$Project = "your-project-id"
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false

function New-UploadApiKey {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return [Convert]::ToBase64String($bytes) -replace '[+/=]', 'x'
}

$key = New-UploadApiKey
$tempFile = New-TemporaryFile

try {
    Set-Content -Path $tempFile -Value $key -NoNewline -Encoding ascii

    cmd /c "gcloud secrets describe upload-api-key --project=$Project >nul 2>nul"
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Secret upload-api-key already exists. Adding new version..."
        gcloud secrets versions add upload-api-key --data-file=$tempFile --project=$Project
    }
    else {
        Write-Host "Creating secret upload-api-key..."
        gcloud secrets create upload-api-key --data-file=$tempFile --project=$Project
    }

    if ($LASTEXITCODE -ne 0) {
        throw "gcloud secret command failed"
    }

    $sa = "my-ingest@$Project.iam.gserviceaccount.com"
    Write-Host "Granting $sa access to upload-api-key..."
    gcloud secrets add-iam-policy-binding upload-api-key `
        --project=$Project `
        --member="serviceAccount:$sa" `
        --role="roles/secretmanager.secretAccessor" `
        --quiet | Out-Null

    Write-Host ""
    Write-Host "UPLOAD_API_KEY created (shown once). Use it for desktop /upload-url if you need signed GCS PUTs:"
    Write-Host $key
    Write-Host ""
    Write-Host "Add to local .env for dev testing:"
    Write-Host "UPLOAD_API_KEY=$key"
    Write-Host ""
    Write-Host "Redeploy Cloud Run so UPLOAD_API_KEY secret is mounted (push to main or run cloudbuild)."
}
finally {
    Remove-Item -Force $tempFile
}
