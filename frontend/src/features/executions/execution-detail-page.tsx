import { RotateCcw } from "lucide-react";
import { Link, useParams } from "react-router-dom";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { CodeBlock, CopyButton } from "@/components/data-display/code-block";
import { StatusPill } from "@/components/data-display/status";
import { KeyValue, Metric, MetricGrid, Panel } from "@/components/shared/panel";
import { ErrorState } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { configEntries, formatParam } from "@/features/agents/params";
import { isActive, useExecution } from "@/features/executions/api";
import { executionDuration, useNow } from "@/features/executions/execution-bits";
import { useTask } from "@/features/tasks/api";
import { cn } from "@/lib/utils/cn";
import { formatDateTime, formatDuration, formatNumber, formatTimePrecise } from "@/lib/utils/format";
import { parseId } from "@/lib/utils/route";
import type { ExecutionError, ExecutionRead } from "@/types/api";

export function ExecutionDetailPage() {
  const id = parseId(useParams().executionId);
  const execution = useExecution(id);
  const taskId = execution.data?.task_id ?? 0;
  const task = useTask(taskId);
  const e = execution.data;
  const now = useNow(e ? isActive(e.status) : false);

  const taskName = task.data?.name ?? (taskId ? `Chat #${taskId}` : "Chat");
  return (
    <>
      <TopBar
        crumbs={[{ label: "Run history", to: "/executions" }, { label: taskName, to: taskId ? `/tasks/${taskId}` : undefined }, { label: `Run #${id}` }]}
        actions={
          e && (
            <Button asChild title="Opens the chat this run belongs to">
              <Link to={`/tasks/${e.task_id}`}><RotateCcw /> Back to chat</Link>
            </Button>
          )
        }
      />
      <PageBody>
        {execution.isPending ? (
          <div className="space-y-4"><Skeleton className="h-7 w-64" /><Skeleton className="h-28 w-full" /><Skeleton className="h-80 w-full" /></div>
        ) : execution.isError ? (
          <ErrorState error={execution.error} onRetry={() => void execution.refetch()} />
        ) : (
          <ExecutionView execution={execution.data} taskName={taskName} now={now} />
        )}
      </PageBody>
    </>
  );
}

function ExecutionView({ execution: e, taskName, now }: { execution: ExecutionRead; taskName: string; now: number }) {
  const active = isActive(e.status);
  // Failed or cancelled: any output shown is what the model produced before it stopped.
  const stoppedEarly = e.status === "failed" || e.status === "cancelled";
  const duration = executionDuration(e, now);
  const hasUsage = e.input_tokens != null || e.output_tokens != null;
  const conversation = e.execution_context?.conversation_history ?? [];

  return (
    <>
      <PageHeading
        title={`Execution #${e.execution_id}`}
        meta={
          <span className="text-[12.5px] text-fg-3">
            Task{" "}
            <Link to={`/tasks/${e.task_id}`} className="text-fg hover:underline">{taskName}</Link>
            {" · "}Agent{" "}
            {e.agent_id ? (
              <Link to={`/agents/${e.agent_id}`} className="tabular-nums text-fg hover:underline">{e.agent_config.name}</Link>
            ) : (
              <span className="tabular-nums text-fg-2">{e.agent_config.name} (deleted)</span>
            )}
            {" · "}created <span className="tabular-nums">{formatDateTime(e.created_at)}</span>
          </span>
        }
      >
        <StatusPill status={e.status} />
        {active && <span className="text-[12px] text-fg-3" aria-live="polite">Refreshing every 2s</span>}
      </PageHeading>

      <MetricGrid className="mb-4 grid-cols-2 lg:grid-cols-4">
        <Metric label="Created">{formatTimePrecise(e.created_at)}</Metric>
        <Metric label="Duration">{e.status === "created" ? "queued" : formatDuration(duration)}</Metric>
        <Metric label="Started">{formatTimePrecise(e.started_at)}</Metric>
        <Metric label={e.status === "failed" ? "Failed at" : e.status === "cancelled" ? "Cancelled at" : "Completed"}>{formatTimePrecise(e.completed_at)}</Metric>
        <Metric label="Provider">{e.agent_config.provider}</Metric>
        <Metric label="Model" sub={e.response_model && e.response_model !== e.agent_config.model ? `answered by ${e.response_model}` : undefined}>
          {e.agent_config.model}
        </Metric>
        <Metric label="Tokens">{hasUsage ? `${formatNumber(e.input_tokens)} in / ${formatNumber(e.output_tokens)} out` : "—"}</Metric>
        <Metric label="Stop reason">{e.stop_reason ?? "—"}</Metric>
      </MetricGrid>
      {e.provider_request_id && (
        <div className="-mt-1 mb-4 flex items-center justify-between gap-3 rounded-md border border-line bg-surface px-4 py-2">
          <span className="min-w-0 truncate text-[12.5px] text-fg-2">
            Provider request ID <span className="ml-2 tabular-nums text-fg">{e.provider_request_id}</span>
          </span>
          <CopyButton value={e.provider_request_id} label="Copy request ID" iconOnly />
        </div>
      )}

      <Timeline execution={e} />

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-4">
          {e.error && <ErrorPanel error={e.error} />}
          <Tabs defaultValue={!stoppedEarly || e.final_output !== null ? "output" : "input"}>
            <TabsList>
              {(!stoppedEarly || e.final_output !== null) && (
                <TabsTrigger value="output">{stoppedEarly ? "Partial output" : "Output"}</TabsTrigger>
              )}
              <TabsTrigger value="input">Input</TabsTrigger>
              <TabsTrigger value="conversation" disabled={conversation.length === 0}>
                Conversation{conversation.length > 0 && <span className="ml-1.5 tabular-nums text-fg-3">{conversation.length}</span>}
              </TabsTrigger>
            </TabsList>
            <TabsContent value="output" className="pt-4">
              {e.final_output !== null ? (
                <CodeBlock
                  value={e.final_output}
                  meta={`${stoppedEarly ? "partial output, kept from the stopped run" : "output"}${e.output_tokens != null ? ` · ${formatNumber(e.output_tokens)} tokens` : ""}`}
                />
              ) : (
                <div className="rounded-md border border-dashed border-line px-4 py-10 text-center text-fg-2">
                  {active ? "Waiting for the model… this page updates automatically." : "No output was recorded."}
                </div>
              )}
            </TabsContent>
            <TabsContent value="input" className="pt-4">
              <CodeBlock value={e.input_prompt} meta={`input prompt${e.input_tokens != null ? ` · ${formatNumber(e.input_tokens)} tokens` : ""}`} />
            </TabsContent>
            <TabsContent value="conversation" className="space-y-3 pt-4">
              {conversation.map((turn, i) => (
                <div key={i} className="overflow-hidden rounded-md border border-line">
                  <div className="border-b border-line bg-raised/50 px-4 py-2 tabular-nums text-[11.5px] text-fg-3">turn {i + 1}</div>
                  <div className="grid divide-y divide-line">
                    <Turn role="input" text={turn.input_prompt} />
                    <Turn role="output" text={turn.output_prompt} />
                  </div>
                </div>
              ))}
            </TabsContent>
          </Tabs>
        </div>

        <aside>
          <Panel title="Agent snapshot" description="Captured when the execution was created">
            <dl>
              <KeyValue label="Name">{e.agent_config.name}</KeyValue>
              <KeyValue label="Provider">{e.agent_config.provider}</KeyValue>
              <KeyValue label="Model">{e.agent_config.model}</KeyValue>
              <KeyValue label="Max tokens">{formatNumber(e.agent_config.config.max_tokens)}</KeyValue>
              {configEntries(e.agent_config.config).map(([name, value]) => (
                <KeyValue key={name} label={name}>{formatParam(value)}</KeyValue>
              ))}
            </dl>
            <details className="group border-t border-line">
              <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-2.5 font-medium">
                System prompt
                <span className="text-[12px] font-normal text-accent group-open:hidden">Show</span>
                <span className="hidden text-[12px] font-normal text-accent group-open:inline">Hide</span>
              </summary>
              <pre className="max-h-80 overflow-auto px-4 pb-4 tabular-nums text-[12px] leading-relaxed whitespace-pre-wrap text-fg-2">
                {e.agent_config.system_prompt || "No system prompt."}
              </pre>
            </details>
          </Panel>
        </aside>
      </div>
    </>
  );
}

function Turn({ role, text }: { role: "input" | "output"; text: string }) {
  return (
    <div className="px-4 py-3">
      <div className="mb-1.5 text-[12.5px] font-medium text-fg-2 capitalize">{role}</div>
      <pre className="tabular-nums text-[12.5px] leading-relaxed whitespace-pre-wrap text-fg">{text}</pre>
    </div>
  );
}

function Timeline({ execution: e }: { execution: ExecutionRead }) {
  const finalTone = e.status === "failed" ? "bg-st-failed" : e.status === "completed" ? "bg-st-completed" : "bg-st-cancelled";
  const steps = [
    { label: "Created", at: e.created_at, done: true, tone: "bg-st-created" },
    { label: "Running", at: e.started_at, done: e.started_at !== null, tone: "bg-st-running", live: e.status === "running" },
    {
      label: e.status === "failed" ? "Failed" : e.status === "cancelled" ? "Cancelled" : "Completed",
      at: e.completed_at,
      done: e.completed_at !== null,
      tone: finalTone,
    },
  ];
  return (
    <ol aria-label="Lifecycle" className="flex flex-col gap-3 rounded-md border border-line bg-surface px-4 py-3 sm:flex-row sm:items-center">
      {steps.map((step, i) => (
        <li key={step.label} className="flex flex-1 items-center gap-3 last:flex-none">
          <span className="flex items-center gap-2 whitespace-nowrap">
            <span aria-hidden className={cn("size-2 rounded-full", step.done ? step.tone : "border border-line-strong", step.live && "animate-pulse-dot")} />
            <span className={cn("font-medium", !step.done && "text-fg-3")}>{step.label}</span>
            <span className="tabular-nums text-[12px] text-fg-3">{step.at ? formatTimePrecise(step.at) : "—"}</span>
          </span>
          {i < steps.length - 1 && <span aria-hidden className="hidden h-px flex-1 bg-line sm:block" />}
        </li>
      ))}
    </ol>
  );
}

function ErrorPanel({ error }: { error: ExecutionError }) {
  const details = Object.entries(error.details ?? {});
  return (
    <section role="alert" className="overflow-hidden rounded-md border border-st-failed/35 border-l-2 border-l-st-failed bg-st-failed/[0.06]">
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 pt-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="tabular-nums text-[13px] font-medium text-st-failed">{error.code}</span>
          {error.error_type && <span className="rounded-sm border border-st-failed/35 px-1.5 py-0.5 tabular-nums text-[11px] text-st-failed/90">{error.error_type}</span>}
          {error.retryable && <span className="rounded-sm border border-line-strong px-1.5 py-0.5 tabular-nums text-[11px] text-fg-2">retryable</span>}
        </div>
        <CopyButton value={JSON.stringify(error, null, 2)} label="Copy JSON" />
      </div>
      <p className="px-4 pt-2 pb-3 text-fg">{error.message}</p>
      {details.length > 0 && (
        <dl className="grid gap-x-8 gap-y-1.5 border-t border-st-failed/20 px-4 py-3 tabular-nums text-[12px] sm:grid-cols-2">
          {details.map(([key, value]) => (
            <div key={key} className="flex justify-between gap-4">
              <dt className="text-fg-3">{key}</dt>
              <dd className="truncate text-fg">{typeof value === "string" ? value : JSON.stringify(value)}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}
