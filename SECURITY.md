# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem.
Use GitHub's private reporting instead: **Security → Report a vulnerability** on this repository.

Include what you found, how to reproduce it, and which version or commit you used.
You will get an answer within seven days. Once a fix is released, the report is published
as a security advisory, with credit if you want it.

## Supported versions

Until version 1.0, only the latest release gets security fixes.

## What kweights handles

- It reads S3 keys from OpenShift AI connection Secrets when a job runs. Keys are never sent to the
  browser, logged or stored in the job database.
- Hugging Face tokens are held in memory for the duration of a job and never written to disk.
- Access to projects is decided by Kubernetes RBAC through `SubjectAccessReview`.

See the "Security model" section of the README for details.
