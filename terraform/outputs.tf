output "service_account_email" {
  description = "Set GitHub secret GCP_SERVICE_ACCOUNT to this value."
  value       = google_service_account.ingest.email
}

output "ingest_bucket" {
  description = "Set GitHub secret INGEST_BUCKET to this value."
  value       = google_storage_bucket.ingest.name
}

output "vault_rag_bucket" {
  description = "Set GitHub secret VAULT_RAG_GCS_BUCKET to this value."
  value       = google_storage_bucket.vault_rag.name
}

output "artifact_repo" {
  value = google_artifact_registry_repository.ingest.repository_id
}

output "secret_ids" {
  description = "Add secret versions yourself. Terraform only creates empty shells."
  value       = [for secret in google_secret_manager_secret.app : secret.secret_id]
}
