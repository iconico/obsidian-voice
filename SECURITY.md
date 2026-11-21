# Security Policy

## Supported versions

This project is a single-line repository. Fixes land on `main`.

## What to report

Report anything that could leak recordings, vault notes, deploy keys, HMAC credentials, or Cloud Run upload tokens. Examples:

- Unauthenticated `/upload` or `/upload-url`
- Secrets checked into the repo or Cloud Build logs
- Signed URL generation that does not expire or is overly broad
- Path traversal when writing vault notes

## How to report

Use GitHub **Security Advisories** on this repository (Security tab, then "Report a vulnerability"). That keeps the report private until a fix is ready.

Do not open a public issue for a vulnerability. Do not attach recordings, `.env` files, or service-account keys.

## What we will do

We will acknowledge the report, confirm whether it is exploitable, and ship a fix on `main` before any public write-up.

## Operator notes

HMAC keys, `UPLOAD_API_KEY`, and the GitHub deploy key are equivalent to passwords. Store them in Secret Manager or a password manager. Rotate them if they appear in a ticket, chat, or CI log.
