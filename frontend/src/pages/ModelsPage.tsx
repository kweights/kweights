// Models: the folders in the chosen connection's bucket, their checks, and where to deploy them from.
import {
  Alert, Button, Card, CardBody, ClipboardCopy, Content, DescriptionList, DescriptionListDescription,
  DescriptionListGroup, DescriptionListTerm, EmptyState, EmptyStateActions, EmptyStateBody, EmptyStateFooter, Flex,
  FlexItem, Gallery, Grid, GridItem, List, ListItem, Modal, ModalBody, ModalFooter, ModalHeader, PageSection, Spinner,
  TextInput, Title,
} from "@patternfly/react-core";
import { CubesIcon, SyncAltIcon } from "@patternfly/react-icons";
import { ExpandableRowContent, Table, Tbody, Td, Th, Thead, Tr } from "@patternfly/react-table";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { StatusLabel } from "../components/StatusLabel";
import { TargetPicker } from "../components/TargetPicker";
import { useToast } from "../components/Toasts";
import { useSession, useTarget } from "../context";
import { bytes, date } from "../format";
import type { ModelDetail, ModelList, ModelSummary } from "../types";

export function ModelsPage() {
  const target = useTarget();
  const notify = useToast();
  const navigate = useNavigate();
  const ns = target.project?.name;
  const conn = target.connection?.name;
  const key = `${ns}/${conn}`;
  const [loaded, setLoaded] = useState<{ key: string; list: ModelList } | null>(null);
  const [failed, setFailed] = useState<{ key: string; message: string } | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [toDelete, setToDelete] = useState<ModelSummary | null>(null);

  const load = useCallback(async () => {
    if (!ns || !conn) return;
    const k = `${ns}/${conn}`;
    try {
      const list = await api.models(ns, conn);
      setLoaded({ key: k, list });
      setFailed(null);
    } catch (e) {
      setFailed({ key: k, message: (e as Error).message });
    }
  }, [ns, conn]);

  const refresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  useEffect(() => {
    if (!ns || !conn) return;
    let live = true;
    const k = `${ns}/${conn}`;
    api.models(ns, conn)
      .then((list) => { if (live) { setLoaded({ key: k, list }); setFailed(null); } })
      .catch((e: Error) => { if (live) setFailed({ key: k, message: e.message }); });
    return () => { live = false; };
  }, [ns, conn]);

  // Results of another connection are never shown while the new one loads.
  const data = loaded?.key === key ? loaded.list : null;
  const error = failed?.key === key ? failed.message : null;

  const recheck = async (item: ModelSummary) => {
    if (!ns || !conn) return;
    try {
      const r = await api.recheck(ns, conn, item.prefix);
      notify(r.status === "OK" ? "success" : "warning",
        r.status === "OK" ? `${item.prefix}: complete` : `${item.prefix}: ${r.issues.join("; ")}`);
    } catch (e) {
      notify("danger", (e as Error).message);
    }
    load();
  };

  const models = data?.items.filter((i) => i.is_model) ?? [];
  const attention = models.filter((i) => i.status === "FAIL" || i.status === "WARN").length;

  return (
    <>
      <PageSection>
        <Flex justifyContent={{ default: "justifyContentSpaceBetween" }} alignItems={{ default: "alignItemsCenter" }}>
          <Title headingLevel="h1">Models</Title>
          <Button variant="secondary" icon={<SyncAltIcon />} onClick={refresh} isDisabled={!conn || refreshing}
            isLoading={refreshing}>Refresh</Button>
        </Flex>
        <Content component="p" className="ml-muted">
          Folders in the connection's bucket, with the result of the completeness check.
        </Content>
      </PageSection>
      <PageSection>
        <Card><CardBody><TargetPicker /></CardBody></Card>
      </PageSection>
      <PageSection>
        {error && <Alert variant="danger" isInline title={error} />}
        {!error && conn && !data && <Spinner aria-label="Reading the bucket" />}
        {data && (
          <>
            <Gallery hasGutter minWidths={{ default: "160px" }} style={{ marginBottom: "1rem" }}>
              <Summary label="Models" value={String(models.length)} />
              <Summary label="Total size" value={bytes(data.total_size)} />
              <Summary label="Need attention" value={String(attention)} />
              <Summary label="Bucket" value={data.connection.bucket} long />
            </Gallery>
            {data.truncated && (
              <Alert variant="warning" isInline style={{ marginBottom: "1rem" }}
                title="The bucket holds more objects than kweights lists (MAX_LISTED_OBJECTS): some folders are missing." />
            )}
            {data.items.length === 0 ? (
              <EmptyState titleText="This bucket is empty" icon={CubesIcon} headingLevel="h2">
                <EmptyStateBody>Import a model from Hugging Face to see it here.</EmptyStateBody>
                <EmptyStateFooter>
                  <EmptyStateActions>
                    <Button onClick={() => navigate("/import")}>Import a model</Button>
                  </EmptyStateActions>
                </EmptyStateFooter>
              </EmptyState>
            ) : (
              <Card>
                <Table aria-label="Models in the bucket" variant="compact">
                  <Thead>
                    <Tr>
                      <Th screenReaderText="Details" />
                      <Th>Folder</Th>
                      <Th>Status</Th>
                      <Th modifier="nowrap">Size</Th>
                      <Th visibility={["hiddenOnMd", "visibleOnLg"]}>Files</Th>
                      <Th visibility={["hiddenOnMd", "visibleOnLg"]}>Imported</Th>
                      <Th screenReaderText="Actions" />
                    </Tr>
                  </Thead>
                  {data.items.map((item, rowIndex) => {
                    const isOpen = open.has(`${key}|${item.prefix}`);
                    const src = item.source;
                    return (
                      <Tbody key={item.prefix || "(root)"} isExpanded={isOpen}>
                        <Tr>
                          <Td expand={{
                            rowIndex, isExpanded: isOpen,
                            onToggle: () => setOpen((s) => {
                              const n = new Set(s);
                              const id = `${key}|${item.prefix}`;
                              if (n.has(id)) n.delete(id); else n.add(id);
                              return n;
                            }),
                          }} />
                          <Td dataLabel="Folder" id={`simple-node${rowIndex}`}>
                            <div className="ml-mono"><strong>{item.prefix || "(bucket root)"}</strong></div>
                            <div className="ml-muted ml-small">
                              {src?.repo_id ? `${src.repo_id}${src.revision && src.revision !== "main" ? ` @ ${src.revision}` : ""}`
                                : "imported outside kweights"}
                            </div>
                          </Td>
                          <Td dataLabel="Status">
                            <StatusLabel status={item.status} />
                            {item.issues.length > 0 && (
                              <div className="ml-small ml-muted">{item.issues.slice(0, 2).join("; ")}
                                {item.issues.length > 2 ? " …" : ""}</div>
                            )}
                          </Td>
                          <Td dataLabel="Size" modifier="nowrap">{bytes(item.size)}</Td>
                          <Td dataLabel="Files" visibility={["hiddenOnMd", "visibleOnLg"]}>{item.file_count}</Td>
                          <Td dataLabel="Imported" visibility={["hiddenOnMd", "visibleOnLg"]}>
                            <div>{date(src?.imported_at ?? item.last_modified)}</div>
                            {src?.imported_by && <div className="ml-muted ml-small">by {src.imported_by}</div>}
                          </Td>
                          <Td isActionCell>
                            <Flex spaceItems={{ default: "spaceItemsSm" }} flexWrap={{ default: "nowrap" }}>
                              {item.is_model && item.status !== "IMPORTING" && (
                                <Button variant="secondary" size="sm" onClick={() => recheck(item)}>Check</Button>
                              )}
                              {data.can_delete && item.prefix && item.status !== "IMPORTING" && (
                                <Button variant="danger" size="sm" onClick={() => setToDelete(item)}>Delete</Button>
                              )}
                            </Flex>
                          </Td>
                        </Tr>
                        {isOpen && (
                          <Tr isExpanded>
                            <Td colSpan={7}>
                              <ExpandableRowContent>
                                <Detail ns={ns!} conn={conn!} item={item} />
                              </ExpandableRowContent>
                            </Td>
                          </Tr>
                        )}
                      </Tbody>
                    );
                  })}
                </Table>
              </Card>
            )}
          </>
        )}
      </PageSection>
      {toDelete && ns && conn && (
        <DeleteModal ns={ns} conn={conn} item={toDelete} onClose={(deleted) => {
          setToDelete(null);
          if (deleted) load();
        }} />
      )}
    </>
  );
}

function Summary({ label, value, long }: { label: string; value: string; long?: boolean }) {
  // A long value (a bucket name, often with a UUID) gets two columns and a smaller font.
  return (
    <Card isCompact className={long ? "ml-summary-long" : undefined}>
      <CardBody>
        <div className="ml-muted ml-small">{label}</div>
        <div className={long ? "ml-mono ml-summary-long-value" : undefined} title={long ? value : undefined}
          style={long ? undefined : { fontSize: "1.4rem", fontWeight: 600 }}>{value}</div>
      </CardBody>
    </Card>
  );
}

function Detail({ ns, conn, item }: { ns: string; conn: string; item: ModelSummary }) {
  // With one admin-configured bucket there is no real project: the admin knows which one has the connection.
  const isStatic = useSession().config.connections_source === "static";
  const [d, setD] = useState<ModelDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.model(ns, conn, item.prefix).then(setD).catch((e: Error) => setError(e.message));
  }, [ns, conn, item.prefix]);
  if (error) return <Alert variant="danger" isInline title={error} />;
  if (!d) return <Spinner size="md" aria-label="Loading the folder" />;
  return (
    <Grid hasGutter>
      <GridItem lg={7}>
        <Title headingLevel="h3" size="md">{d.file_count} files</Title>
        {d.issues.length > 0 && (
          <List>{d.issues.map((i) => <ListItem key={i}>{i}</ListItem>)}</List>
        )}
        <div className="ml-file-list">
          <Table aria-label={`Files in ${item.prefix}`} variant="compact" borders={false}>
            <Tbody>
              {d.files.map((f) => (
                <Tr key={f.path}>
                  <Td className="ml-mono">{f.path}</Td>
                  <Td modifier="nowrap">{bytes(f.size)}</Td>
                </Tr>
              ))}
            </Tbody>
          </Table>
        </div>
      </GridItem>
      <GridItem lg={5}>
        {item.is_model ? (
          <Card isCompact>
            <CardBody>
              <Title headingLevel="h3" size="md">Deploy in OpenShift AI</Title>
              <Content component="p" className="ml-small ml-muted">
                In the project, choose Deploy model, then this connection and path.
              </Content>
              <DescriptionList isCompact className="ml-deploy">
                {!isStatic && (
                  <DescriptionListGroup>
                    <DescriptionListTerm>Project</DescriptionListTerm>
                    <DescriptionListDescription>{d.deploy.project}</DescriptionListDescription>
                  </DescriptionListGroup>
                )}
                <DescriptionListGroup>
                  <DescriptionListTerm>Connection</DescriptionListTerm>
                  <DescriptionListDescription>{d.deploy.connection}</DescriptionListDescription>
                </DescriptionListGroup>
                <DescriptionListGroup>
                  <DescriptionListTerm>Path</DescriptionListTerm>
                  <DescriptionListDescription>
                    <ClipboardCopy isReadOnly hoverTip="Copy" clickTip="Copied">{d.deploy.path}</ClipboardCopy>
                  </DescriptionListDescription>
                </DescriptionListGroup>
              </DescriptionList>
            </CardBody>
          </Card>
        ) : (
          <Alert variant="warning" isInline
            title="This folder has no config.json or GGUF file, so a model server cannot load it." />
        )}
      </GridItem>
    </Grid>
  );
}

function DeleteModal({ ns, conn, item, onClose }: {
  ns: string; conn: string; item: ModelSummary; onClose: (deleted: boolean) => void;
}) {
  const notify = useToast();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const confirm = async () => {
    setBusy(true);
    try {
      const r = await api.deleteModel(ns, conn, item.prefix);
      notify("success", `Deleted ${item.prefix} (${r.deleted} files)`);
      onClose(true);
    } catch (e) {
      notify("danger", (e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal isOpen variant="small" onClose={() => onClose(false)} aria-labelledby="ml-delete-title">
      <ModalHeader title={`Delete ${item.prefix}?`} labelId="ml-delete-title" titleIconVariant="danger" />
      <ModalBody>
        <Content component="p">
          This permanently deletes <strong>{item.file_count} files ({bytes(item.size)})</strong> from the bucket.
          Model servers that use this path fail at their next start.
        </Content>
        <Flex direction={{ default: "column" }} spaceItems={{ default: "spaceItemsSm" }}>
          <FlexItem>Type <strong className="ml-mono">{item.prefix}</strong> to confirm:</FlexItem>
          <FlexItem>
            <TextInput aria-label="Folder name" value={typed} onChange={(_e, v) => setTyped(v)} autoFocus />
          </FlexItem>
        </Flex>
      </ModalBody>
      <ModalFooter>
        <Button variant="danger" onClick={confirm} isDisabled={typed !== item.prefix || busy} isLoading={busy}>
          Delete
        </Button>
        <Button variant="link" onClick={() => onClose(false)}>Cancel</Button>
      </ModalFooter>
    </Modal>
  );
}

