import { Label } from "@patternfly/react-core";

type Color = "green" | "orange" | "red" | "grey" | "blue" | "purple";

const STATUS: Record<string, [string, Color]> = {
  OK: ["Ready", "green"],
  WARN: ["Warning", "orange"],
  FAIL: ["Broken", "red"],
  INFO: ["Not a model", "grey"],
  IMPORTING: ["Importing", "blue"],
  queued: ["Queued", "grey"],
  running: ["Running", "blue"],
  done: ["Done", "green"],
  failed: ["Failed", "red"],
  cancelled: ["Cancelled", "grey"],
  interrupted: ["Interrupted", "orange"],
};

export function StatusLabel({ status }: { status: string }) {
  const [text, color] = STATUS[status] ?? [status, "grey"];
  return <Label color={color} isCompact>{text}</Label>;
}
