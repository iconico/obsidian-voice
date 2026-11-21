# Terraform: GCP bootstrap

Creates the buckets, Artifact Registry repo, ingest service account, IAM, and empty Secret Manager shells. It does **not** deploy Cloud Run. Push to `main` (or run `gcloud builds submit`) after this.

## Prerequisites

- Terraform 1.6+
- `gcloud auth application-default login`
- Billing enabled on the project

## Apply

```bash
cp terraform.tfvars.example terraform.tfvars
# edit project_id and globally unique bucket names
terraform init
terraform plan
terraform apply
```

Then add secret **versions** (Terraform does not store secret values):

```powershell
echo -n "Bearer YOUR_TOKEN" | gcloud secrets versions add plaud-bearer-token --data-file=-
echo -n "YOUR_KEY" | gcloud secrets versions add upload-api-key --data-file=-
```

Use the outputs as GitHub Actions secrets. See [docs/technical-setup.md](../docs/technical-setup.md).
