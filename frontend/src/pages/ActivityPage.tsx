// Activity: import jobs with live progress. Polls while jobs run.
import {
  Alert, Button, Card, CardBody, CardHeader, CardTitle, Content, EmptyState, EmptyStateActions, EmptyStateBody,
  EmptyStateFooter, ExpandableSection, Flex, FlexItem, Modal, ModalBody, ModalFooter, ModalHeader, PageSection,
  Progress, ProgressMeasureLocation, ProgressVariant, Spinner, Stack, StackItem, TextInput, Title,
} from "@patternfly/react-core";
import { ArrowRightIcon, HistoryIcon } from "@patternfly/react-icons";
import { Table, Tbody, Td, Tr } from "@patternfly/react-table";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api";
import { StatusLabel } from "../components/StatusLabel";
import { useToast } from "../components/Toasts";
import { useSession } from "../context";
import { bytes, date, duration } from "../format";
import type { Job } from "../types";

const FAST = 1500;   // ms between polls while a job is active and the page is visible
const SLOW = 8000;
const ACTIVE = new Set(["queued", "running"]);
const STOPPED = new Set(["failed", "cancelled", "interrupted"]);

export function ActivityPage() {
  const { user, config } = useSession();
  const notify = useToast();
  const navigate = useNavigate();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resuming, setResuming] = useState<Job | null>(null);
  const refresh = useRef<() => void>(() => undefined);

  useEffect(() => {
    let timer: number | undefined;
    let live = true;
    const poll = async () => {
      window.clearTimeout(timer);
      let next = SLOW;
      try {
        const list = await api.jobs();
        if (!live) return;
        setJobs(list);
        setError(null);
        if (list.some((j) => ACTIVE.has(j.state)) && document.visibilityState === "visible") next = FAST;
      } catch (e) {
        if (!live) return;
        setError((e as Error).message);
      }
      timer = window.setTimeout(poll, next);
    };
    refresh.current = poll;
    poll();
    const onVisible = () => document.visibilityState === "visible" && poll();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      live = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
    } catch (e) {
      notify("danger", (e as Error).message);
    }
    refresh.current();
  };

  const resume = (job: Job) => (job.needs_token ? setResuming(job) : act(() => api.resumeJob(job.id, null)));

  return (
    <>
      <PageSection>
        <Title headingLevel="h1">Activity</Title>
        <Content component="p" className="ml-muted">
          {user.is_admin ? "All import jobs (you are a kweights admin)." : "Your import jobs."}
          {" "}{config.import_runner === "kweights" ? "Each import is a KWeight that runs as a Job in its project"
            : "Jobs run on the server"}: you can close this page.
        </Content>
      </PageSection>
      <PageSection>
        {error && <Alert variant="danger" isInline title={error} style={{ marginBottom: "1rem" }} />}
        {jobs === null && !error && <Spinner aria-label="Loading jobs" />}
        {jobs?.length === 0 && (
          <EmptyState titleText="No imports yet" icon={HistoryIcon} headingLevel="h2">
            <EmptyStateBody>Imports you start appear here, with their progress.</EmptyStateBody>
            <EmptyStateFooter>
              <EmptyStateActions><Button onClick={() => navigate("/import")}>Import a model</Button></EmptyStateActions>
            </EmptyStateFooter>
          </EmptyState>
        )}
        <Stack hasGutter>
          {jobs?.map((job) => (
            <StackItem key={job.id}>
              <JobCard job={job} canAct={job.created_by === user.username || user.is_admin}
                onCancel={() => act(() => api.cancelJob(job.id))}
                onResume={() => resume(job)}
                onRemove={() => act(() => api.removeJob(job.id))} />
            </StackItem>
          ))}
        </Stack>
      </PageSection>
      {resuming && (
        <ResumeModal job={resuming} onClose={(token) => {
          const job = resuming;
          setResuming(null);
          if (token !== undefined) act(() => api.resumeJob(job.id, token || null));
        }} />
      )}
    </>
  );
}

function JobCard({ job, canAct, onCancel, onResume, onRemove }: {
  job: Job; canAct: boolean; onCancel: () => void; onResume: () => void; onRemove: () => void;
}) {
  const pct = job.total ? Math.min(100, (job.done / job.total) * 100) : job.state === "done" ? 100 : 0;
  const filesDone = job.files.filter((f) => f.status === "done" || f.status === "skipped").length;
  const current = job.files.find((f) => f.status === "downloading" || f.status === "uploading");
  let detail = job.message;
  if (current?.status === "uploading" && current.size) {
    detail = `Uploading ${current.path} (${Math.round((current.uploaded / current.size) * 100)}%)`;
  }
  const variant = job.state === "failed" ? ProgressVariant.danger
    : job.state === "done" ? ProgressVariant.success : undefined;

  const actions = canAct ? (
    <Flex spaceItems={{ default: "spaceItemsSm" }}>
      {ACTIVE.has(job.state) && <Button variant="secondary" size="sm" onClick={onCancel}>Cancel</Button>}
      {STOPPED.has(job.state) && <Button size="sm" onClick={onResume}>Resume</Button>}
      {!ACTIVE.has(job.state) && (
        <Button variant="secondary" size="sm" onClick={onRemove}
          title="Remove from this list (the model stays in the bucket)">Remove</Button>
      )}
    </Flex>
  ) : undefined;

  return (
    <Card isCompact>
      <CardHeader actions={actions ? { actions, hasNoOffset: true } : undefined}>
        <CardTitle>
          <Flex spaceItems={{ default: "spaceItemsSm" }} alignItems={{ default: "alignItemsCenter" }}>
            <FlexItem><strong>{job.repo_id}</strong></FlexItem>
            <FlexItem><ArrowRightIcon aria-label="into" /></FlexItem>
            <FlexItem className="ml-mono">{job.prefix}/</FlexItem>
            <FlexItem><StatusLabel status={job.state} /></FlexItem>
          </Flex>
          <div className="ml-muted ml-small" style={{ fontWeight: "normal" }}>
            {job.namespace} · {job.connection_display_name}{job.bucket && ` (bucket ${job.bucket})`}
            {job.created_by && ` · started by ${job.created_by}`} · {date(job.created_at)}
            {job.kind === "kweight" && <> · KWeight <span className="ml-mono">{job.name}</span></>}
          </div>
        </CardTitle>
      </CardHeader>
      <CardBody>
        <Progress value={pct} title={detail} variant={variant} measureLocation={ProgressMeasureLocation.outside}
          aria-label={`${job.repo_id}: ${pct.toFixed(0)}%`}
          helperText={`${bytes(job.done)} of ${bytes(job.total)}`
            + (job.speed ? ` · ${bytes(job.speed)}/s · ${duration(job.eta)} left` : "")} />
        {job.error && <Alert variant="danger" isInline isPlain title={job.error} style={{ marginTop: "0.5rem" }} />}
        {job.check && (
          <Alert variant={job.check.status === "OK" ? "success" : "warning"} isInline isPlain style={{ marginTop: "0.5rem" }}
            title={job.check.status === "OK" ? "Check passed: the model is complete."
              : `Check: ${job.check.issues.join("; ")}`} />
        )}
        <ExpandableSection toggleText={`Files (${filesDone} of ${job.files.length} done)`} style={{ marginTop: "0.5rem" }}>
          <Table aria-label="Files of this import" variant="compact" borders={false}>
            <Tbody>
              {job.files.map((f) => (
                <Tr key={f.path}>
                  <Td className="ml-mono">{f.path}</Td>
                  <Td modifier="nowrap">{f.status}</Td>
                  <Td modifier="nowrap">
                    {f.status === "downloading" && f.size ? `${bytes(f.downloaded)} / ${bytes(f.size)}` : bytes(f.size)}
                  </Td>
                </Tr>
              ))}
            </Tbody>
          </Table>
        </ExpandableSection>
      </CardBody>
    </Card>
  );
}

function ResumeModal({ job, onClose }: { job: Job; onClose: (token?: string) => void }) {
  const [token, setToken] = useState("");
  return (
    <Modal isOpen variant="small" onClose={() => onClose()} aria-labelledby="ml-resume-title">
      <ModalHeader title="Resume import" labelId="ml-resume-title" />
      <ModalBody>
        <Content component="p">
          {job.repo_id} is gated or private. If kweights restarted since the import began, enter the
          Hugging Face token again. Otherwise leave the field empty.
        </Content>
        <TextInput type="password" aria-label="Hugging Face token" placeholder="hf_…" value={token}
          onChange={(_e, v) => setToken(v)} autoComplete="off" autoFocus />
      </ModalBody>
      <ModalFooter>
        <Button onClick={() => onClose(token.trim())}>Resume</Button>
        <Button variant="link" onClick={() => onClose()}>Cancel</Button>
      </ModalFooter>
    </Modal>
  );
}
