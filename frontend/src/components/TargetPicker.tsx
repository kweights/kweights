// Project + S3 connection selector shown on the Import and Models pages. On the Import page,
// with the kweights operator, a PVC can be chosen instead of an S3 connection.
import {
  Alert, Flex, FlexItem, FormGroup, FormSelect, FormSelectOption, Spinner, ToggleGroup, ToggleGroupItem,
} from "@patternfly/react-core";

import { useSession, useTarget } from "../context";
import type { Pvc } from "../types";

function pvcLabel(p: Pvc): string {
  const parts = [p.display_name === p.name ? p.name : `${p.display_name} (${p.name})`];
  if (p.size) parts.push(p.size);
  if (p.model_path && p.usable) parts.push(`holds ${p.model_path}`);
  return parts.join(" · ") + (p.problem ? ` (${p.problem})` : "");
}

export function TargetPicker({ allowPvc = false }: { allowPvc?: boolean }) {
  const t = useTarget();
  const { config } = useSession();
  const isStatic = config.connections_source === "static";
  const pvcMode = allowPvc && t.pvcsAvailable && t.destination === "pvc";

  if (t.error) return <Alert variant="danger" isInline title={t.error} />;
  if (t.projects === null) return <Spinner size="lg" aria-label="Loading projects" />;
  if (t.projects.length === 0) {
    return (
      <Alert variant="info" isInline title="You cannot import into any project yet">
        kweights shows the OpenShift AI projects where you have the edit or admin role.
        Ask a project admin to add you to a project, then reload this page.
      </Alert>
    );
  }
  return (
    <Flex spaceItems={{ default: "spaceItemsMd" }} alignItems={{ default: "alignItemsFlexEnd" }}>
      {!isStatic && (
        <FlexItem>
          <FormGroup label="Project" fieldId="ml-project">
            <FormSelect id="ml-project" value={t.project?.name ?? ""} onChange={(_e, v) => t.setProject(v)}>
              {t.projects.map((p) => (
                <FormSelectOption key={p.name} value={p.name}
                  label={p.display_name === p.name ? p.name : `${p.display_name} (${p.name})`} />
              ))}
            </FormSelect>
          </FormGroup>
        </FlexItem>
      )}
      {allowPvc && t.pvcsAvailable && (
        <FlexItem>
          <FormGroup label="Store in" fieldId="ml-destination" role="radiogroup">
            <ToggleGroup aria-label="Store the model in">
              <ToggleGroupItem text="S3 connection" buttonId="ml-dest-s3" isSelected={t.destination === "s3"}
                onChange={() => t.setDestination("s3")} />
              <ToggleGroupItem text="PVC" buttonId="ml-dest-pvc" isSelected={t.destination === "pvc"}
                onChange={() => t.setDestination("pvc")} />
            </ToggleGroup>
          </FormGroup>
        </FlexItem>
      )}
      {pvcMode ? (
        <FlexItem>
          <FormGroup label="PVC (cluster storage)" fieldId="ml-pvc">
            {t.pvcs === null ? <Spinner size="md" aria-label="Loading PVCs" /> : (
              <FormSelect id="ml-pvc" value={t.pvc?.name ?? ""} isDisabled={!t.pvcs.length}
                onChange={(_e, v) => t.setPvc(v)}>
                {t.pvcs.length === 0 && <FormSelectOption value="" label="No PVC in this project" />}
                {t.pvcs.map((p) => (
                  <FormSelectOption key={p.name} value={p.name} isDisabled={!p.usable} label={pvcLabel(p)} />
                ))}
              </FormSelect>
            )}
          </FormGroup>
        </FlexItem>
      ) : (
      <FlexItem>
        <FormGroup label="S3 connection" fieldId="ml-connection">
          {t.connections === null ? <Spinner size="md" aria-label="Loading connections" /> : (
            <FormSelect id="ml-connection" value={t.connection?.name ?? ""} isDisabled={!t.connections.length}
              onChange={(_e, v) => t.setConnection(v)}>
              {t.connections.length === 0 && <FormSelectOption value="" label="No S3 connection in this project" />}
              {t.connections.map((c) => (
                <FormSelectOption key={c.name} value={c.name} isDisabled={!c.usable}
                  label={`${c.display_name} · bucket ${c.bucket || "?"}${c.usable ? "" : " (not usable)"}`} />
              ))}
            </FormSelect>
          )}
        </FormGroup>
      </FlexItem>
      )}
      {pvcMode && t.pvcs !== null && t.pvcs.length === 0 && (
        <FlexItem>
          <Alert variant="info" isInline isPlain
            title="Add cluster storage to this project in the OpenShift AI dashboard, or create a PVC." />
        </FlexItem>
      )}
      {!pvcMode && t.connections !== null && t.connections.length === 0 && !isStatic && (
        <FlexItem>
          <Alert variant="info" isInline isPlain
            title="Add an S3 connection to this project in the OpenShift AI dashboard (Connections tab)." />
        </FlexItem>
      )}
    </Flex>
  );
}
