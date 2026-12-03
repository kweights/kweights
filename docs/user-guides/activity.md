---
title: Follow imports
description: The Activity page shows your import jobs; cancel, resume and remove them.
---

The **Activity** page lists your import jobs, newest first.
Members of `adminGroups` see every user's jobs.

## A job

Each job shows the repository, the project, connection and bucket, who started it, a progress
bar, and the file being transferred. Expand **Files** to see each file with its state.

| State         | Meaning                                                                            |
| ------------- | ---------------------------------------------------------------------------------- |
| `queued`      | Waiting for a free worker. `imports.workers` jobs run at the same time (default 2) |
| `running`     | Downloading, uploading or checking                                                 |
| `done`        | All files are in the bucket and the check ran. The check result is shown           |
| `failed`      | An error stopped the job. The message says why                                     |
| `cancelled`   | You cancelled it                                                                   |
| `interrupted` | kweights restarted while the job ran                                               |

## How a job runs

For each file, the job:

1. skips it if the bucket already has a file with that name and size;
2. otherwise downloads it to the staging volume, resuming after network errors;
3. uploads it to the bucket, compares the size, and deletes the local copy.

Then it writes `.kweights.json` and checks the folder.
Only one file at a time is on the staging volume.

Before a queued job starts, kweights checks again that its owner may still import into the project.

## Cancel, resume, remove

- **Cancel** stops a queued or running job. Files already uploaded stay in the bucket.
- **Resume** restarts a failed, cancelled or interrupted job. Finished files are skipped.
  For a gated or private model, kweights may ask for the token again, because tokens are never
  saved.
- **Remove** takes a job that is not running off the list. The model stays in the bucket.
