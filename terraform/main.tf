resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "storage.googleapis.com",
    "secretmanager.googleapis.com",
    "eventarc.googleapis.com",
    "aiplatform.googleapis.com",
    "discoveryengine.googleapis.com",
    "iam.googleapis.com",
  ])

  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

resource "google_service_account" "ingest" {
  account_id   = var.service_account_id
  display_name = "Obsidian ingest pipeline"
  depends_on   = [google_project_service.apis]
}

resource "google_storage_bucket" "ingest" {
  name                        = var.ingest_bucket
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "vault_rag" {
  name                        = var.vault_rag_bucket
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false

  depends_on = [google_project_service.apis]
}

resource "google_artifact_registry_repository" "ingest" {
  location      = var.region
  repository_id = var.artifact_repo
  description   = "Cloud Run images for the ingest pipeline"
  format        = "DOCKER"

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret" "app" {
  for_each  = toset(var.secret_ids)
  secret_id = each.key

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_project_iam_member" "ingest_roles" {
  for_each = toset([
    "roles/run.admin",
    "roles/cloudbuild.builds.editor",
    "roles/secretmanager.secretAccessor",
    "roles/discoveryengine.editor",
    "roles/iam.serviceAccountUser",
    "roles/iam.serviceAccountTokenCreator",
    "roles/eventarc.eventReceiver",
    "roles/artifactregistry.writer",
  ])

  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_storage_bucket_iam_member" "ingest_object_admin" {
  for_each = {
    ingest    = google_storage_bucket.ingest.name
    vault_rag = google_storage_bucket.vault_rag.name
  }

  bucket = each.value
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_secret_manager_secret_iam_member" "ingest_accessor" {
  for_each  = google_secret_manager_secret.app
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.ingest.email}"
}
