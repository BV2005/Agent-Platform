import { cn } from "@/lib/utils/cn";
import type { ExecutionStatus, TaskStatus } from "@/types/api";

type AnyStatus = TaskStatus | ExecutionStatus;

const LABEL: Record<AnyStatus, string> = {
  pending: "Pending",
  in_progress: "In progress",
  created: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

const TONE: Record<AnyStatus, string> = {
  pending: "text-st-pending",
  in_progress: "text-st-running",
  created: "text-st-created",
  running: "text-st-running",
  completed: "text-st-completed",
  failed: "text-st-failed",
  cancelled: "text-st-cancelled",
};

const LIVE = new Set<AnyStatus>(["running", "in_progress"]);

export function statusLabel(status: AnyStatus): string {
  return LABEL[status];
}

/** 6px dot + label: the default way to show a status inside tables and lists. */
export function StatusDot({ status, className }: { status: AnyStatus; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2 whitespace-nowrap", className)}>
      <span
        aria-hidden
        className={cn("size-1.5 rounded-full bg-current", TONE[status], LIVE.has(status) && "animate-pulse-dot")}
      />
      <span className={cn(status === "failed" ? TONE.failed : "text-fg")}>{LABEL[status]}</span>
    </span>
  );
}

/** Tinted pill used next to page titles. */
export function StatusPill({ status, className }: { status: AnyStatus; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-6 items-center gap-1.5 rounded-full border border-current/30 bg-current/10 px-2.5 text-[12px] font-medium",
        TONE[status],
        className,
      )}
    >
      <span aria-hidden className={cn("size-1.5 rounded-full bg-current", LIVE.has(status) && "animate-pulse-dot")} />
      {LABEL[status]}
    </span>
  );
}
