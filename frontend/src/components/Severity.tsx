import { SEV_ICON } from "../meta";
import type { Finding } from "../types";

export function SevChip({ f }: { f: Pick<Finding, "kind" | "severity"> }) {
  const label = f.kind === "strength" ? "Strength" : f.kind === "observation" ? "Info" : f.kind === "gap" ? "Gap"
    : f.kind === "restricted" ? "Restricted" : f.severity;
  return (
    <span className={`sev ${label}`}>
      <span aria-hidden>{SEV_ICON[label]}</span>
      {label}
    </span>
  );
}

export function StatusLabel({ status }: { status: string }) {
  const icon = status === "verified" ? "✓" : status === "withheld" ? "✕" : "…";
  const text = status === "verified" ? "Passed guardrails" : status === "withheld" ? "Withheld" : "Draft";
  return <span className={`status ${status}`}>{icon} {text}</span>;
}
