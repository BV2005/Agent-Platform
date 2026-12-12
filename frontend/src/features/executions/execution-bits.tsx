import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { StatusDot } from "@/components/data-display/status";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { isActive } from "@/features/executions/api";
import { durationMs, formatDuration, formatNumber, formatRelative } from "@/lib/utils/format";
import type { ExecutionRead, ExecutionSummary } from "@/types/api";

/** Fields shared by a full execution and a list summary. */
type ExecutionTiming = Pick<ExecutionSummary, "status" | "started_at" | "completed_at">;
type ExecutionTokens = Pick<ExecutionRead, "input_tokens" | "output_tokens">;

/** Re-renders every second while `active`, for live durations. */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  return now;
}

export function executionDuration(e: ExecutionTiming, now: number): number | null {
  return durationMs(e.started_at, e.completed_at, now);
}

export function DurationCell({ execution, now }: { execution: ExecutionTiming; now: number }) {
  if (execution.status === "running") {
    return <span className="text-st-running">running {formatDuration(executionDuration(execution, now))}</span>;
  }
  if (execution.status === "created") return <span className="text-fg-3">queued</span>;
  return <>{formatDuration(executionDuration(execution, now))}</>;
}

export function tokensText(e: ExecutionTokens): string {
  if (e.input_tokens == null && e.output_tokens == null) return "—";
  return `${formatNumber(e.input_tokens)} / ${formatNumber(e.output_tokens)}`;
}

function firstLine(text: string): string {
  return text.split("\n", 1)[0] ?? "";
}

interface ExecutionsTableProps {
  executions: ExecutionSummary[];
  /** Show the task and model columns (cross-task views) instead of the input column. */
  showTask?: boolean;
}

export function ExecutionsTable({ executions, showTask = false }: ExecutionsTableProps) {
  const now = useNow(executions.some((e) => isActive(e.status)));
  return (
    <Table>
      <THead>
        <Th className="w-20">ID</Th>
        <Th>Status</Th>
        <Th>{showTask ? "Task" : "Input"}</Th>
        {showTask && <Th className="max-lg:hidden">Model</Th>}
        <Th align="right" className="max-md:hidden" title="input / output tokens">Tokens</Th>
        <Th align="right">Duration</Th>
        <Th align="right" className="max-sm:hidden">Created</Th>
      </THead>
      <TBody>
        {executions.map((e) => (
          <Tr key={e.execution_id} to={`/executions/${e.execution_id}`}>
            <Td mono>
              <Link to={`/executions/${e.execution_id}`} className="text-fg hover:underline">#{e.execution_id}</Link>
            </Td>
            <Td><StatusDot status={e.status} /></Td>
            <Td className="max-w-[22rem]">
              {showTask ? (
                <span className="block truncate">{e.task_name}</span>
              ) : (
                <span className="block truncate tabular-nums text-[12.5px] text-fg-2">{firstLine(e.input_preview)}</span>
              )}
              {e.error && <span className="block truncate tabular-nums text-[11.5px] text-st-failed/80">{e.error.code}</span>}
            </Td>
            {showTask && <Td mono className="max-lg:hidden">{e.response_model ?? e.model ?? "—"}</Td>}
            <Td mono align="right" className="max-md:hidden">{tokensText(e)}</Td>
            <Td mono align="right"><DurationCell execution={e} now={now} /></Td>
            <Td mono align="right" className="max-sm:hidden" title={e.created_at}>{formatRelative(e.created_at, now)}</Td>
          </Tr>
        ))}
      </TBody>
    </Table>
  );
}
