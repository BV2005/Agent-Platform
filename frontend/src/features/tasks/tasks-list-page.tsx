import { CircleCheck, MoreHorizontal, Pencil, Plus, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { Pagination } from "@/components/data-display/pagination";
import { StatusDot, statusLabel } from "@/components/data-display/status";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Panel } from "@/components/shared/panel";
import { EmptyState, ErrorState, errorMessage, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Select } from "@/components/ui/field";
import { useAllAgents } from "@/features/agents/api";
import { useCreateTask, useDeleteTask, useTasks, useUpdateTask } from "@/features/tasks/api";
import { TaskFormDialog } from "@/features/tasks/task-form-dialog";
import { ApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils/cn";
import { formatDate, formatRelative } from "@/lib/utils/format";
import { TASK_STATUSES, type TaskRead, type TaskStatus } from "@/types/api";

const LIMIT = 20;

export function TasksListPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const offset = Math.max(0, Number(searchParams.get("offset") ?? 0) || 0);
  const statusParam = searchParams.get("status");
  const status = TASK_STATUSES.includes(statusParam as TaskStatus) ? (statusParam as TaskStatus) : undefined;
  const agentId = Number(searchParams.get("agent_id")) || undefined;

  const tasks = useTasks({ limit: LIMIT, offset, status, agent_id: agentId });
  const agents = useAllAgents();
  const agentNames = useMemo(() => new Map(agents.data?.map((a) => [a.id, a.name])), [agents.data]);

  const creating = searchParams.get("new") === "1";
  const presetAgent = Number(searchParams.get("agent")) || undefined;
  const [editing, setEditing] = useState<TaskRead | null>(null);
  const [toDelete, setToDelete] = useState<TaskRead | null>(null);
  const create = useCreateTask();
  const update = useUpdateTask(editing?.id ?? 0);
  const remove = useDeleteTask();
  const navigate = useNavigate();

  const setParam = (changes: Record<string, string | undefined>) => {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(changes)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    setSearchParams(next);
  };
  const startChat = () => navigate("/");
  const closeCreate = () => setParam({ new: undefined, agent: undefined });

  const confirmDelete = () => {
    if (!toDelete) return;
    remove.mutate(toDelete.id, {
      onSuccess: () => {
        toast.success(`Deleted “${toDelete.name}”`);
        setToDelete(null);
      },
      onError: (error) => {
        const busy = error instanceof ApiError && error.status === 409;
        toast.error(busy ? "This chat has an answer in progress" : "Could not delete the chat", {
          description: busy ? "Wait for its execution to finish, then delete it." : errorMessage(error),
        });
        setToDelete(null);
      },
    });
  };

  const filtered = Boolean(status || agentId);

  return (
    <>
      <TopBar crumbs={[{ label: "All chats" }]} actions={<Button variant="primary" onClick={startChat}><Plus /> New chat</Button>} />
      <PageBody>
        <PageHeading title="All chats" description="Every chat with your agents. A chat’s status follows its latest message." />

        <Panel
          title={
            <div className="flex flex-wrap items-center gap-3 font-normal">
              <div role="radiogroup" aria-label="Filter by status" className="flex flex-wrap rounded-sm border border-line bg-code p-0.5">
                {[undefined, ...TASK_STATUSES].map((s) => (
                  <button
                    key={s ?? "all"}
                    role="radio"
                    aria-checked={status === s}
                    onClick={() => setParam({ status: s, offset: undefined })}
                    className={cn(
                      "h-6 rounded-[3px] px-2.5 text-[12px] transition-colors",
                      status === s ? "bg-raised font-medium text-fg shadow-sm" : "text-fg-2 hover:text-fg",
                    )}
                  >
                    {s ? statusLabel(s) : "All"}
                  </button>
                ))}
              </div>
            </div>
          }
          actions={
            <Select
              aria-label="Filter by agent"
              className="w-48"
              value={agentId ?? ""}
              onChange={(e) => setParam({ agent_id: e.target.value || undefined, offset: undefined })}
            >
              <option value="">All agents</option>
              {agents.data?.map((a) => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
            </Select>
          }
          footer={tasks.data && tasks.data.total > 0 && (
            <Pagination offset={offset} limit={LIMIT} total={tasks.data.total} noun="tasks" onOffsetChange={(o) => setParam({ offset: o ? String(o) : undefined })} />
          )}
        >
          {tasks.isPending ? (
            <TableSkeleton columns={5} />
          ) : tasks.isError ? (
            <ErrorState error={tasks.error} onRetry={() => void tasks.refetch()} />
          ) : tasks.data.total === 0 ? (
            filtered ? (
              <EmptyState
                icon={CircleCheck}
                title="No chats match these filters"
                action={<Button size="sm" onClick={() => setParam({ status: undefined, agent_id: undefined, offset: undefined })}>Clear filters</Button>}
              />
            ) : (
              <EmptyState
                icon={CircleCheck}
                title="No chats yet"
                description="Start one from New chat: pick an agent and send your first message."
                action={<Button variant="primary" onClick={startChat}><Plus /> New chat</Button>}
              />
            )
          ) : (
            <Table>
              <THead>
                <Th>Task</Th>
                <Th>Agent</Th>
                <Th>Status</Th>
                <Th align="right" className="max-md:hidden">Created</Th>
                <Th align="right">Updated</Th>
                <Th className="w-12"><span className="sr-only">Actions</span></Th>
              </THead>
              <TBody>
                {tasks.data.items.map((task) => (
                  <Tr key={task.id} to={`/tasks/${task.id}`}>
                    <Td className="max-w-96">
                      <div className="flex items-baseline gap-2">
                        <Link to={`/tasks/${task.id}`} className="truncate font-medium hover:underline">{task.name}</Link>
                        <span className="shrink-0 tabular-nums text-[12px] text-fg-3">#{task.id}</span>
                      </div>
                      {task.description && <p className="truncate text-[12px] text-fg-3">{task.description}</p>}
                    </Td>
                    <Td>
                      {task.agent_id ? (
                        <Link to={`/agents/${task.agent_id}`} className="tabular-nums text-[12.5px] text-fg-2 hover:text-fg hover:underline">
                          {agentNames.get(task.agent_id) ?? `agent #${task.agent_id}`}
                        </Link>
                      ) : (
                        <span className="text-fg-3 italic">No agent</span>
                      )}
                    </Td>
                    <Td><StatusDot status={task.status} /></Td>
                    <Td mono align="right" className="max-md:hidden">{formatDate(task.created_at)}</Td>
                    <Td mono align="right" title={task.updated_at}>{formatRelative(task.updated_at)}</Td>
                    <Td className="pr-2">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${task.name}`}><MoreHorizontal /></Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent>
                          <DropdownMenuItem onSelect={() => navigate(`/tasks/${task.id}`)}>Open</DropdownMenuItem>
                          <DropdownMenuItem onSelect={() => setEditing(task)}><Pencil /> Edit</DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem destructive onSelect={() => setToDelete(task)}><Trash2 /> Delete</DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          )}
        </Panel>
      </PageBody>

      <TaskFormDialog
        open={creating}
        onOpenChange={(open) => !open && closeCreate()}
        defaultAgentId={presetAgent}
        pending={create.isPending}
        onSubmit={async (body) => {
          const task = await create.mutateAsync(body);
          toast.success(`Created “${task.name}”`);
          navigate(`/tasks/${task.id}`);
        }}
      />
      <TaskFormDialog
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
        task={editing ?? undefined}
        pending={update.isPending}
        onSubmit={async (body) => {
          await update.mutateAsync(body);
          toast.success("Task saved");
          setEditing(null);
        }}
      />
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete “${toDelete?.name ?? "chat"}”?`}
        description="The chat and all of its messages are deleted permanently. A chat with an answer in progress can’t be deleted."
        confirmLabel="Delete chat"
        pending={remove.isPending}
        onConfirm={confirmDelete}
      />
    </>
  );
}
