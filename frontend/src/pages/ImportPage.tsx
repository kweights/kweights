// Import: read a model card from Hugging Face, choose files and a folder, start the import.
import {
  ActionGroup, Alert, Button, Card, CardBody, CardTitle, Checkbox, Content, DescriptionList,
  DescriptionListDescription, DescriptionListGroup, DescriptionListTerm, ExpandableSection, Flex, FlexItem, Form,
  FormGroup, FormHelperText, Gallery, Grid, GridItem, HelperText, HelperTextItem, InputGroup, InputGroupItem, Label,
  LabelGroup, PageSection, Spinner, TextInput, Title,
} from "@patternfly/react-core";
import { EyeIcon, EyeSlashIcon } from "@patternfly/react-icons";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { TargetPicker } from "../components/TargetPicker";
import { useToast } from "../components/Toasts";
import { useSession, useTarget } from "../context";
import { bytes, count, date, WEIGHT_RE } from "../format";
import type { HfFile, ModelCard, PrefixInfo } from "../types";

const BYTES_PER_PARAM_BF16 = 2;

export function ImportPage() {
  const target = useTarget();
  const { config } = useSession();
  const operator = config.import_runner === "kweights";
  const [model, setModel] = useState("");
  const [token, setToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [loading, setLoading] = useState(false);
  const [card, setCard] = useState<ModelCard | null>(null);
  const [error, setError] = useState<string | null>(null);

  const lookUp = async (e: FormEvent) => {
    e.preventDefault();
    if (!model.trim()) return;
    setLoading(true);
    setError(null);
    setCard(null);
    try {
      // With an S3 target the server also says whether the folder exists there.
      const s3 = target.destination === "s3" ? target.connection?.name : undefined;
      setCard(await api.inspect(model.trim(), token.trim() || null, s3 && target.project?.name, s3));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <PageSection>
        <Title headingLevel="h1">Import a model</Title>
        <Content component="p" className="ml-muted">
          Copy a model from Hugging Face into {target.pvcsAvailable ? "an S3 connection or a PVC" : "an S3 connection"}
          {" "}of your project. The import runs {operator ? "as a Job in the project" : "on the server"}:
          you can close this page and follow it under Activity.
        </Content>
      </PageSection>
      <PageSection>
        <Card>
          <CardBody>
            <TargetPicker allowPvc />
          </CardBody>
        </Card>
      </PageSection>
      <PageSection>
        <Card>
          <CardBody>
            <Form onSubmit={lookUp}>
              <Grid hasGutter>
                <GridItem md={7}>
                  <FormGroup label="Hugging Face model" fieldId="ml-model" isRequired>
                    <TextInput id="ml-model" value={model} onChange={(_e, v) => setModel(v)} isRequired
                      placeholder="Qwen/Qwen3-0.6B or https://huggingface.co/…" autoComplete="off"
                      spellCheck={false} />
                  </FormGroup>
                </GridItem>
                <GridItem md={5}>
                  <FormGroup label="Hugging Face token" fieldId="ml-token">
                    <InputGroup>
                      <InputGroupItem isFill>
                        <TextInput id="ml-token" type={showToken ? "text" : "password"} value={token}
                          onChange={(_e, v) => setToken(v)} placeholder="hf_… (only for gated or private models)"
                          autoComplete="off" spellCheck={false} />
                      </InputGroupItem>
                      <InputGroupItem>
                        <Button variant="control" onClick={() => setShowToken(!showToken)}
                          aria-label={showToken ? "Hide token" : "Show token"}
                          icon={showToken ? <EyeSlashIcon /> : <EyeIcon />} />
                      </InputGroupItem>
                    </InputGroup>
                    <FormHelperText>
                      <HelperText>
                        <HelperTextItem>
                          {operator ? "Stored in a Secret in your project, deleted with the import."
                            : "Kept in server memory for this import only; never saved."}
                        </HelperTextItem>
                      </HelperText>
                    </FormHelperText>
                  </FormGroup>
                </GridItem>
              </Grid>
              <ActionGroup>
                <Button type="submit" isLoading={loading} isDisabled={loading || !model.trim()}>
                  {loading ? "Reading the model card…" : "Look up"}
                </Button>
              </ActionGroup>
            </Form>
          </CardBody>
        </Card>
      </PageSection>
      {error && (
        <PageSection>
          <Alert variant="danger" isInline title="Could not load the model">{error}</Alert>
        </PageSection>
      )}
      {card && <ModelCardView key={`${card.repo_id}@${card.revision}`} card={card} token={token.trim() || null} />}
    </>
  );
}

// ---------------------------------------------------------------------------------------------

function ModelCardView({ card, token }: { card: ModelCard; token: string | null }) {
  const target = useTarget();
  const notify = useToast();
  const navigate = useNavigate();
  const recommended = useMemo(() => new Set(card.files.filter((f) => f.selected).map((f) => f.path)), [card]);
  const [selected, setSelected] = useState<Set<string>>(recommended);
  const [typedPrefix, setTypedPrefix] = useState<string | null>(null);   // null: use the suggestion
  const [lastQuant, setLastQuant] = useState<string | null>(
    card.files.find((f) => f.selected && f.quant)?.quant ?? null);
  const [checked, setChecked] = useState<{ key: string; info: PrefixInfo | { error: string } } | null>(null);
  const [starting, setStarting] = useState(false);

  const chosen = card.files.filter((f) => selected.has(f.path));
  const size = chosen.reduce((s, f) => s + (f.size ?? 0), 0);
  const weightBytes = chosen.filter((f) => WEIGHT_RE.test(f.path)).reduce((s, f) => s + (f.size ?? 0), 0);
  const quants = [...new Set(chosen.filter((f) => f.quant).map((f) => f.quant as string))];

  // GGUF repos: one folder per quantization. Until the user types a name, the folder follows
  // the quantization ticked last.
  const quant = lastQuant && quants.includes(lastQuant) ? lastQuant : quants[0] ?? null;
  const suggested = !card.gguf ? card.prefix : quant ? `${card.prefix_base}-${quant}` : card.prefix_base;
  const prefix = typedPrefix ?? suggested;

  // Does the folder exist in the chosen connection, or is an import into it running?
  // (PVCs are not mounted in this app: the operator checks them.)
  const ns = target.project?.name;
  const toPvc = target.destination === "pvc";
  const pvc = toPvc ? target.pvc?.name : undefined;
  const conn = toPvc ? undefined : target.connection?.name;
  const checkKey = `${ns}|${conn}|${prefix.trim()}`;
  useEffect(() => {
    if (!ns || !conn || !prefix.trim()) return;
    const key = `${ns}|${conn}|${prefix.trim()}`;
    const timer = window.setTimeout(() => {
      api.prefix(ns, conn, prefix.trim())
        .then((info) => setChecked({ key, info }))
        .catch((e: Error) => setChecked({ key, info: { error: e.message } }));
    }, 400);
    return () => window.clearTimeout(timer);
  }, [ns, conn, prefix]);
  const prefixInfo = checked?.key === checkKey ? checked.info : null;

  const toggle = useCallback((f: HfFile, on: boolean) => {
    setSelected((s) => {
      const next = new Set(s);
      if (on) next.add(f.path); else next.delete(f.path);
      return next;
    });
    if (on && f.quant) setLastQuant(f.quant);
  }, []);

  const tk = card.token;
  const busy = !toPvc && prefixInfo && "busy" in prefixInfo && prefixInfo.busy;
  const prefixError = !toPvc && prefixInfo && "error" in prefixInfo ? prefixInfo.error : null;
  const canStart = chosen.length > 0 && tk.can_download !== false && !busy && !prefixError && !!ns
    && !!(conn || pvc) && !starting;

  const start = async () => {
    if (!ns || !(conn || pvc)) return;
    setStarting(true);
    try {
      await api.createJob({
        namespace: ns, ...(pvc ? { pvc } : { connection: conn }),
        repo_id: card.repo_id, revision: card.revision, prefix: prefix.trim(),
        files: chosen.map(({ path, size: s }) => ({ path, size: s })),
        token, needs_token: Boolean(card.gated || card.private),
      });
      notify("success", `Import of ${card.repo_id} started`);
      navigate("/activity");
    } catch (e) {
      notify("danger", (e as Error).message);
      setStarting(false);
    }
  };

  const baseModel = Array.isArray(card.base_model) ? card.base_model[0] : card.base_model;

  return (
    <PageSection>
      <Grid hasGutter>
        <GridItem lg={7}>
          <Card isFullHeight>
            <CardTitle>
              <Title headingLevel="h2">
                <a href={card.url} target="_blank" rel="noopener noreferrer">{card.repo_id}</a>
              </Title>
              <div className="ml-muted ml-small">
                by {card.author} · revision {card.revision}{card.sha ? ` (${card.sha.slice(0, 7)})` : ""}
                {" "}· updated {date(card.last_modified)}
              </div>
            </CardTitle>
            <CardBody>
              <LabelGroup numLabels={10}>
                {card.pipeline_tag && <Label isCompact>{card.pipeline_tag}</Label>}
                {card.library && <Label isCompact>{card.library}</Label>}
                {card.license && <Label isCompact>Licence: {card.license}</Label>}
                {card.gated ? <Label isCompact color="orange">Gated</Label> : <Label isCompact color="green">Open</Label>}
                {card.private && <Label isCompact color="orange">Private</Label>}
                {card.gguf && <Label isCompact color="purple">GGUF</Label>}
                {baseModel && <Label isCompact>Base: {baseModel}</Label>}
                {card.tags.slice(0, 5).map((t) => <Label key={t} isCompact color="blue">{t}</Label>)}
              </LabelGroup>
              <Gallery hasGutter minWidths={{ default: "140px" }} style={{ marginTop: "1rem" }}>
                <Stat label="Parameters" value={card.parameters ? count(card.parameters) : "–"} />
                <Stat label="Download size" value={bytes(size)} />
                {card.gguf ? (
                  <Stat label="Weights in memory" value={`≈ ${bytes(weightBytes)}`} hint="GGUF file size, plus the KV cache" />
                ) : (
                  <Stat label="Weights in memory" value={`≈ ${bytes(card.parameters
                    ? card.parameters * BYTES_PER_PARAM_BF16 : weightBytes)}`}
                  hint={card.parameters ? "parameters in BF16, plus the KV cache" : "weight files, plus the KV cache"} />
                )}
                <Stat label="Downloads" value={count(card.downloads)} hint={`${count(card.likes)} likes`} />
              </Gallery>
              <ExpandableSection toggleText="Model card (README)" style={{ marginTop: "1rem" }}>
                {card.readme_html ? (
                  // Sanitised on the server with nh3 (hf.py): only safe tags and attributes remain.
                  // eslint-disable-next-line no-restricted-syntax
                  <div className="ml-readme" dangerouslySetInnerHTML={{ __html: card.readme_html }} />
                ) : <p className="ml-muted">This model has no README.</p>}
              </ExpandableSection>
            </CardBody>
          </Card>
        </GridItem>

        <GridItem lg={5}>
          <Card isFullHeight>
            <CardTitle><Title headingLevel="h2">Import</Title></CardTitle>
            <CardBody>
              <Flex direction={{ default: "column" }} spaceItems={{ default: "spaceItemsMd" }}>
                <TokenNotices card={card} />
                <FormGroup label={toPvc ? "Folder on the PVC" : "Folder in the bucket"} fieldId="ml-prefix" isRequired>
                  <TextInput id="ml-prefix" value={prefix} spellCheck={false}
                    onChange={(_e, v) => setTypedPrefix(v)}
                    validated={busy || prefixError ? "error" : "default"} />
                  <FormHelperText>
                    <HelperText>
                      {toPvc ? <PvcHelp prefix={prefix} /> : (
                        <PrefixHelp info={prefixInfo} prefix={prefix} bucket={target.connection?.bucket} />
                      )}
                      {card.gguf && quants.length > 1 && (
                        <HelperTextItem variant="warning">
                          {quants.length} quantizations ticked ({quants.join(", ")}): they would share one folder,
                          and the GGUF runtime then needs MODEL_FILE. Usually tick only one per import.
                        </HelperTextItem>
                      )}
                    </HelperText>
                  </FormHelperText>
                </FormGroup>

                <div>
                  <Flex justifyContent={{ default: "justifyContentSpaceBetween" }}>
                    <Title headingLevel="h3" size="md">Files</Title>
                    <Flex spaceItems={{ default: "spaceItemsSm" }}>
                      <Button variant="link" isInline onClick={() => setSelected(new Set(recommended))}>Recommended</Button>
                      <Button variant="link" isInline onClick={() => setSelected(new Set(card.files.map((f) => f.path)))}>All</Button>
                      <Button variant="link" isInline onClick={() => setSelected(new Set())}>None</Button>
                    </Flex>
                  </Flex>
                  <div className="ml-file-list" role="group" aria-label="Files to import">
                    {card.files.map((f) => (
                      <Checkbox key={f.path} id={`f-${f.path}`} isChecked={selected.has(f.path)}
                        onChange={(_e, on) => toggle(f, on)}
                        label={
                          <span className="ml-file-row">
                            <span className="ml-mono">{f.weight ? <strong>{f.path}</strong> : f.path}</span>
                            <span className="ml-small ml-muted">{f.quant ? `${f.quant} · ` : ""}{bytes(f.size)}</span>
                          </span>
                        } />
                    ))}
                  </div>
                </div>

                <Flex justifyContent={{ default: "justifyContentSpaceBetween" }}>
                  <FlexItem>{chosen.length} of {card.files.length} files</FlexItem>
                  <FlexItem><strong>{bytes(size)}</strong></FlexItem>
                </Flex>
                <Button onClick={start} isDisabled={!canStart} isLoading={starting} isBlock>
                  Import into {toPvc ? `PVC ${target.pvc?.name ?? ""}` : target.connection?.display_name ?? "the connection"}
                </Button>
                <Content component="small" className="ml-muted">
                  Not ticked by default: duplicate weight formats (.bin when .safetensors exist), original/,
                  ONNX and other runtimes' files, and for GGUF repositories all but one quantization.
                </Content>
              </Flex>
            </CardBody>
          </Card>
        </GridItem>
      </Grid>
    </PageSection>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <DescriptionList>
      <DescriptionListGroup>
        <DescriptionListTerm>{label}</DescriptionListTerm>
        <DescriptionListDescription>
          <strong>{value}</strong>
          {hint && <div className="ml-muted ml-small">{hint}</div>}
        </DescriptionListDescription>
      </DescriptionListGroup>
    </DescriptionList>
  );
}

function TokenNotices({ card }: { card: ModelCard }) {
  const tk = card.token;
  return (
    <>
      {tk.provided && tk.valid === false && <Alert variant="danger" isInline isPlain title="Hugging Face did not accept this token." />}
      {tk.provided && tk.valid && <Alert variant="success" isInline isPlain title={`Token of ${tk.user} accepted.`} />}
      {tk.can_download === false && <Alert variant={card.gated ? "warning" : "danger"} isInline title={tk.message} />}
      {card.gated && tk.can_download && <Alert variant="success" isInline isPlain title="You have access to this gated model." />}
    </>
  );
}

function PvcHelp({ prefix }: { prefix: string }) {
  const target = useTarget();
  const p = target.pvc;
  if (!p) return <HelperTextItem variant="error">Choose a PVC above.</HelperTextItem>;
  return (
    <>
      <HelperTextItem>
        Folder <span className="ml-mono">{p.name}/{prefix.trim()}/</span>. The PVC is then marked as model storage,
        so the dashboard offers it under Deploy model. One model per PVC.
      </HelperTextItem>
      {p.model_path && p.model_path !== prefix.trim() && (
        <HelperTextItem variant="warning">
          This PVC already holds a model in {p.model_path}/: the import is refused unless you use that folder.
        </HelperTextItem>
      )}
      {p.access_modes.includes("ReadWriteOnce") && (
        <HelperTextItem>
          ReadWriteOnce: while a model server uses this PVC, the import can only run on the same node.
        </HelperTextItem>
      )}
    </>
  );
}

function PrefixHelp({ info, prefix, bucket }: {
  info: PrefixInfo | { error: string } | null; prefix: string; bucket?: string;
}) {
  if (!info) return <HelperTextItem><Spinner size="sm" aria-label="Checking the folder" /></HelperTextItem>;
  if ("error" in info) return <HelperTextItem variant="error">{info.error}</HelperTextItem>;
  if (info.busy) {
    return <HelperTextItem variant="error">An import into this folder is running. Choose another name or wait.</HelperTextItem>;
  }
  if (info.exists) {
    return (
      <HelperTextItem variant="warning">
        This folder exists: files with the same name and size are skipped, others are overwritten.
      </HelperTextItem>
    );
  }
  return <HelperTextItem>New folder: <span className="ml-mono">{bucket}/{prefix.trim()}/</span></HelperTextItem>;
}
