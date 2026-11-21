variable "project_id" {
  type        = string
  description = "GCP project ID. Example: your-project-id"
}

variable "region" {
  type        = string
  description = "Default region for Artifact Registry and Cloud Run."
  default     = "us-east1"
}

variable "ingest_bucket" {
  type        = string
  description = "GCS landing-zone bucket name. Must be globally unique."
}

variable "vault_rag_bucket" {
  type        = string
  description = "GCS bucket for the vault markdown corpus used by Vertex AI Search."
}

variable "artifact_repo" {
  type        = string
  description = "Artifact Registry repository ID."
  default     = "my-ingest"
}

variable "service_account_id" {
  type        = string
  description = "Service account ID (the part before @project.iam.gserviceaccount.com)."
  default     = "my-ingest"
}

variable "secret_ids" {
  type        = list(string)
  description = "Secret Manager secret IDs to create (empty shells; add versions yourself)."
  default = [
    "plaud-bearer-token",
    "gemini-api-key",
    "upload-api-key",
    "github-deploy-key",
  ]
}
