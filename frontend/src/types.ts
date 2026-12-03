// Shapes of the JSON the backend returns (backend/kweights/api.py).

export interface User {
  username: string;
  name: string;
  email: string;
  groups: string[];
  allowed: boolean;
  is_admin: boolean;
}

export interface AppConfig {
  version: string;
  auth_mode: "openshift" | "oidc" | "proxy" | "none";
  logout_url: string | null;
  connections_source: "kubernetes" | "static";
  hf_endpoint: string;
  /** local: this app downloads; kweights: imports are KWeights run by the operator. */
  import_runner: "local" | "kweights";
}

export interface Project {
  name: string;
  display_name: string;
  description: string;
  can_import: boolean;
  can_delete: boolean;
}

export interface Connection {
  id: string;
  namespace: string;
  name: string;
  display_name: string;
  description: string;
  endpoint: string;
  bucket: string;
  region: string;
  usable: boolean;
  problem: string | null;
}

/** A PVC that can hold one model (IMPORT_RUNNER=kweights). */
export interface Pvc {
  name: string;
  display_name: string;
  size: string | null;
  storage_class: string | null;
  access_modes: string[];
  phase: string | null;
  /** The folder the dashboard deploys from, when the PVC already holds a model. */
  model_path: string | null;
  usable: boolean;
  problem: string | null;
}

export interface HfFile {
  path: string;
  size: number | null;
  selected: boolean;
  weight: boolean;
  quant: string | null;
}

export interface TokenStatus {
  provided: boolean;
  valid: boolean | null;
  user: string | null;
  can_download: boolean | null;
  message: string;
}

export interface ModelCard {
  repo_id: string;
  revision: string;
  sha: string | null;
  url: string;
  author: string;
  pipeline_tag: string | null;
  library: string | null;
  license: string | null;
  base_model: string | string[] | null;
  tags: string[];
  gated: boolean | string;
  private: boolean;
  downloads: number | null;
  likes: number | null;
  last_modified: string | null;
  parameters: number | null;
  files: HfFile[];
  gguf: boolean;
  token: TokenStatus;
  readme_html: string;
  prefix: string;
  prefix_base: string;
  prefix_exists: boolean | null;
  prefix_busy: boolean | null;
}

export interface PrefixInfo {
  prefix: string;
  exists: boolean;
  busy: boolean;
}

export type CheckStatus = "OK" | "WARN" | "FAIL" | "INFO" | "IMPORTING";

export interface Provenance {
  repo_id?: string;
  revision?: string;
  imported_by?: string;
  imported_at?: string;
  files?: number;
  bytes?: number;
}

export interface ModelSummary {
  prefix: string;
  is_model: boolean;
  size: number;
  file_count: number;
  weight_files: number;
  last_modified: string | null;
  source: Provenance | null;
  status: CheckStatus;
  issues: string[];
}

export interface ModelList {
  connection: Connection;
  can_delete: boolean;
  total_size: number;
  truncated: boolean;
  items: ModelSummary[];
}

export interface ModelDetail extends ModelSummary {
  files: { path: string; size: number; modified: string }[];
  deploy: { project: string; connection: string; path: string };
}

export type JobState = "queued" | "running" | "done" | "failed" | "cancelled" | "interrupted";
export type FileState = "pending" | "downloading" | "uploading" | "done" | "skipped" | "failed";

export interface JobFile {
  path: string;
  size: number | null;
  status: FileState;
  downloaded: number;
  uploaded: number;
}

export interface Job {
  id: string;
  /** Set when the import is a KWeight (IMPORT_RUNNER=kweights). */
  kind?: "kweight";
  name?: string;
  pvc?: string | null;
  namespace: string;
  connection: string;
  connection_display_name: string;
  bucket: string;
  repo_id: string;
  revision: string;
  prefix: string;
  created_by: string;
  created_at: string;
  needs_token: boolean;
  files: JobFile[];
  state: JobState;
  message: string;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  check: { status: CheckStatus; issues: string[] } | null;
  total: number;
  done: number;
  speed: number | null;
  eta: number | null;
}

export interface ImportRequest {
  namespace: string;
  /** An S3 connection, or a PVC. */
  connection?: string;
  pvc?: string;
  repo_id: string;
  revision: string;
  prefix: string;
  files: { path: string; size: number | null }[];
  token: string | null;
  needs_token: boolean;
}
