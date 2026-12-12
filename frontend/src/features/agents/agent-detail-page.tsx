import { CircleCheck, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";

import { AgentMark } from "@/components/chat/agent-mark";
import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { CodeBlock } from "@/components/data-display/code-block";
import { Pagination } from "@/components/data-display/pagination";
import { StatusDot } from "@/components/data-display/status";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { KeyValue, Metric, MetricGrid, Panel } from "@/components/shared/panel";
import { EmptyState, ErrorState, errorMessage, Notice, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgent, useAgentTasks, useDeleteAgent } from "@/features/agents/api";
import { configEntries, formatParam } from "@/features/agents/params";
import { findModel, useModels } from "@/features/models/api";
import { formatDate, formatNumber, formatRelative } from "@/lib/utils/format";
import { parseId } from "@/lib/utils/route";

const TASKS_LIMIT = 10;

export function AgentDetailPage() {
  const id = parseId(useParams().agentId);
  const navigate = useNavigate();
  const agent = useAgent(id);
  const models = useModels();
  const [offset, setOffset] = useState(0);
  const tasks = useAgentTasks(id, { limit: TASKS_LIMIT, offset });
  const [confirming, setConfirming] = useState(false);
  const deleteAgent = useDeleteAgent();

  const a = agent.data;
  const model = a ? findModel(models.data, a.provider, a.model) : undefined;

  const onDelete = () =>
    deleteAgent.mutate(id, {
      onSuccess: () => {
        toast.success(`Deleted ${a?.name ?? "agent"}`, { description: "Its executions were deleted; its tasks were kept and are now unassigned." });
        navigate("/agents");
      },
      onError: (error) => toast.error("Could not delete the agent", { description: errorMessage(error) }),
    });

  return (
    <>
      <TopBar
        crumbs={[{ label: "Agents", to: "/agents" }, { label: a?.name ?? `Agent ${id}` }]}
        actions={
          a && (
            <>
              <Button variant="danger-ghost" onClick={() => setConfirming(true)}>
                <Trash2 /> Delete
              </Button>
              <Button asChild>
                <Link to={`/agents/${id}/edit`}>
                  <Pencil /> Edit configuration
                </Link>
              </Button>
            </>
          )
        }
      />
      <PageBody>
        {agent.isPending ? (
          <div className="space-y-4">
            <Skeleton className="h-7 w-64" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-72 w-full" />
          </div>
        ) : agent.isError ? (
          <ErrorState error={agent.error} onRetry={() => void agent.refetch()} />
        ) : (
          <>
            <PageHeading
              title={
                <span className="flex items-center gap-3">
                  <AgentMark id={agent.data.id} name={agent.data.name} size="lg" />
                  {agent.data.name}
                </span>
              }
              meta={
                <span className="tabular-nums text-[12px] text-fg-3">
                  agent #{agent.data.id} · created {formatDate(agent.data.created_at)} · updated {formatRelative(agent.data.updated_at)}
                </span>
              }
              description={agent.data.description}
            >
              <span className="rounded-sm border border-line-strong bg-raised px-1.5 py-0.5 tabular-nums text-[12px] text-fg-2">{agent.data.provider}</span>
              <span className="rounded-sm border border-line-strong bg-raised px-1.5 py-0.5 tabular-nums text-[12px] text-fg-2">{agent.data.model}</span>
              <Button asChild variant="primary" size="sm" className="ml-auto">
                <Link to={`/?agent=${agent.data.id}`}>Chat with {agent.data.name}</Link>
              </Button>
            </PageHeading>

            <MetricGrid className="mb-6 grid-cols-2 sm:grid-cols-4">
              <Metric label="Max tokens">{formatNumber(agent.data.config.max_tokens)}</Metric>
              {configEntries(agent.data.config).map(([name, value]) => (
                <Metric key={name} label={name}>{formatParam(value)}</Metric>
              ))}
            </MetricGrid>

            <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
              <div className="min-w-0 space-y-6">
                <section>
                  <h2 className="mb-2 text-sm font-semibold">System prompt</h2>
                  <CodeBlock
                    value={agent.data.system_prompt ?? ""}
                    meta={agent.data.system_prompt ? `${formatNumber(agent.data.system_prompt.length)} characters` : "none"}
                    emptyText="No system prompt. Runs send only the task's input."
                    maxHeight="22rem"
                  />
                </section>

                <Panel
                  title="Tasks using this agent"
                  footer={tasks.data && tasks.data.total > TASKS_LIMIT && (
                    <Pagination offset={offset} limit={TASKS_LIMIT} total={tasks.data.total} noun="tasks" onOffsetChange={setOffset} />
                  )}
                >
                  {tasks.isPending ? (
                    <TableSkeleton rows={3} columns={3} />
                  ) : tasks.isError ? (
                    <ErrorState error={tasks.error} onRetry={() => void tasks.refetch()} />
                  ) : tasks.data.total === 0 ? (
                    <EmptyState
                      icon={CircleCheck}
                      title="No tasks use this agent"
                      description="Assign it to a task to run it."
                      action={<Button asChild size="sm"><Link to={`/?agent=${id}`}>Start a chat with this agent</Link></Button>}
                    />
                  ) : (
                    <Table>
                      <THead>
                        <Th>Task</Th>
                        <Th>Status</Th>
                        <Th align="right">Updated</Th>
                      </THead>
                      <TBody>
                        {tasks.data.items.map((task) => (
                          <Tr key={task.id} to={`/tasks/${task.id}`}>
                            <Td>
                              <Link to={`/tasks/${task.id}`} className="font-medium hover:underline">{task.name}</Link>
                              <span className="ml-2 tabular-nums text-[12px] text-fg-3">#{task.id}</span>
                            </Td>
                            <Td><StatusDot status={task.status} /></Td>
                            <Td mono align="right">{formatRelative(task.updated_at)}</Td>
                          </Tr>
                        ))}
                      </TBody>
                    </Table>
                  )}
                </Panel>
              </div>

              <aside className="space-y-4">
                <Panel title="Model">
                  <dl>
                    <KeyValue label="Provider">{agent.data.provider}</KeyValue>
                    <KeyValue label="Model">{agent.data.model}</KeyValue>
                    <KeyValue label="Context window">{formatNumber(model?.context_window)}</KeyValue>
                    <KeyValue label="Max output">{formatNumber(model?.max_output_tokens)}</KeyValue>
                    <KeyValue label="Parameters">{model ? Object.keys(model.parameters).join(", ") || (model.access === "chatgpt" ? "None (ChatGPT plan)" : "max_tokens only") : "—"}</KeyValue>
                  </dl>
                  {model && !model.provider_configured && (
                    <div className="border-t border-line p-3">
                      <Notice tone="warning">Provider not configured on this server. Runs will fail until it has credentials for it.</Notice>
                    </div>
                  )}
                  {models.isSuccess && !model && (
                    <div className="border-t border-line p-3">
                      <Notice tone="warning">This model is not in your catalog, so runs will fail. Add it on the Models page.</Notice>
                    </div>
                  )}
                </Panel>
                <Notice>Agents don’t run on their own. Run a task assigned to this agent to create an execution.</Notice>
              </aside>
            </div>
          </>
        )}
      </PageBody>

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Delete ${a?.name ?? "agent"}?`}
        description="The agent and all its executions are removed permanently. Its tasks are kept and become unassigned. Not possible while one of its executions is queued or running."
        confirmLabel="Delete agent"
        pending={deleteAgent.isPending}
        onConfirm={onDelete}
      />
    </>
  );
}
