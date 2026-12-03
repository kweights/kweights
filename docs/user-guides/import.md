---
title: Import a model
description: Look up a Hugging Face model, choose the files and the target, and start an import.
---

The **Import** page takes a Hugging Face model to a target in one of your data science
projects:

- an **S3 connection**: kweights uploads the files to the connection's bucket;
- a **PVC** (cluster storage), when the [operator](../concepts/kweight-resource.md) is on:
  the files are written in place, and the PVC is marked as model storage.

## Look up the model

Type a repository id such as `Qwen/Qwen3.8-27B`, or paste a link from huggingface.co.
A link may name a branch, tag or commit (`…/tree/<revision>`); kweights imports that revision.
Choose **Look up**.

kweights reads the model card and shows:

- the author, revision and last update;
- labels: task, library, licence, **Gated** or **Open**, **Private**, **GGUF**, base model;
- **Parameters**, **Download size**, an estimate of **Weights in memory**, and downloads;
- the model card itself, under **Model card (README)**.

## Choose the files

The files a model server needs are ticked. Not ticked by default:

- duplicate weight formats: `.bin` files when `.safetensors` files exist;
- the `original/` folder (a second copy of the weights in another format);
- ONNX, TensorFlow, Flax, TF Lite and other runtimes' files;
- hidden files such as `.gitattributes`;
- in GGUF repositories, every quantization but one.

Every file can still be ticked by hand. **Recommended**, **All** and **None** reset the list.
The total size is shown under the list.

### GGUF repositories

A GGUF repository often holds many quantizations of the same model.
kweights ticks one, in this order of preference:
`Q4_K_M`, `Q4_K`, `Q5_K_M`, `Q4_K_S`, `Q6_K`, `Q8_0`, `Q4_0`, `IQ4_XS`, `BF16`, `F16`.

To import another quantization, untick the ticked one and tick yours.
The suggested folder name ends with the quantization, for example
`qwen3.8-27b-gguf-q4_k_m` for `unsloth/Qwen3.8-27B-GGUF`, so two quantizations never share a
folder.

Vision projectors (`mmproj-*`) and draft heads (`mtp-*`) are helper files, not separate models.
Tick them when the runtime needs them. For example, `unsloth/Qwen3.8-27B-GGUF` holds 26
quantizations (480 GB in all), two vision projectors and an MTP draft head. kweights ticks
`Qwen3.8-27B-UD-Q4_K_M.gguf` (16.6 GB), `README.md` and `config.json`.

If you tick more than one quantization, kweights warns you: they would share one folder,
and the GGUF runtime then needs `MODEL_FILE` to pick one.

### Gated and private models

For a gated model, accept its licence on huggingface.co first.
Then enter a Hugging Face token in **Hugging Face token** before **Look up**.

- kweights tells you whether Hugging Face accepted the token and whether you have access.
- The token is kept in server memory for this import only. It is never written to disk.
  If kweights restarts during the import, the job asks for the token again when you resume it.
- With the operator, the token goes into a Secret in your project instead. Deleting the import
  deletes it.

## Choose the target

1. **Project**: the data science projects where you may import. See
   [access and permissions](../administration/access.md).
2. **Store in** (with the operator): **S3 connection** or **PVC**. Without the operator,
   kweights stores models in S3 connections only.
3. **S3 connection**: the S3 connections of that project, as the OpenShift AI dashboard shows
   them. With one shared bucket there is a single choice.
   Or **PVC (cluster storage)**: the PVCs of that project. A PVC holds one model. A PVC that
   holds another model cannot be chosen. See [PVC targets](../administration/storage.md#pvc-targets).
4. **Folder in the bucket** or **Folder on the PVC**: suggested from the model name.
   Lower-case letters, digits, `.`, `_` and `-`, up to 4 levels separated by `/`.

Under the folder, kweights tells you (for an S3 connection):

- **New folder**: nothing is there yet.
- **This folder exists**: files with the same name and size are skipped, others are overwritten.
  Use this to complete an earlier import.
- **An import into this folder is running**: choose another name or wait.

## Start

Choose **Import into** _connection_ (or _PVC_). The [Activity](activity.md) page opens.
You may close the browser: the job keeps running in the cluster.
