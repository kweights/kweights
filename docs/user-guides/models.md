---
title: Browse and check models
description: The Models page lists the folders in a connection's bucket, with their check results.
---

The **Models** page shows the folders in the chosen connection's bucket, with the result of
the completeness check.

## The summary

At the top: the number of models, the total size, how many need attention, and the bucket name.

## The list

Each row is a folder:

- **Folder**, and the Hugging Face repository it came from. Folders without a
  `.kweights.json` file say "imported outside kweights".
- **Status**: `OK`, `WARN`, `FAIL`, or `IMPORTING` while a job writes to it.
  Issues are listed under the status.
- **Size**, **Files**, and **Imported**: when, and by whom.

Expand a row to see its files and the [deploy hint](deploy.md).

A folder without `config.json` or a GGUF file cannot be served as a model. kweights marks it.

## What the check looks at

For a Transformers model (safetensors or `.bin`):

- `config.json` is readable JSON;
- there are weight files, and none is empty;
- every shard named in `model.safetensors.index.json` or `pytorch_model.bin.index.json` is present;
- every `.safetensors` file is exactly as long as its header says;
- tokenizer files are present (a warning if not).

For a GGUF model:

- every GGUF file starts with the magic bytes `GGUF`;
- every part of a split model (`-00001-of-00003.gguf`, …) is present;
- one model per folder (a warning if there are several).

## Check again

**Check** reads the folder again and shows the result. Use it after changing files by hand.

## Delete a model

**Delete** removes every file of the folder from the bucket. You type the folder name to confirm.
Only project admins see this button: users who may `create rolebindings` in the project.
With one shared bucket, members of `adminGroups` may delete.

## Models on PVCs

The Models page browses S3 connections. Models on PVCs are not listed here: the web app does
not mount PVCs. List them with `oc get kweights -n <project>`. Each KWeight shows its target,
size and phase.

## Large buckets

kweights lists at most `MAX_LISTED_OBJECTS` objects per bucket (100,000 by default).
If a bucket holds more, the page says that some folders are missing.
