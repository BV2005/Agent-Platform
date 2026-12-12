import { Bot, MoreHorizontal, Pencil, Plus, Search, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { AgentMark } from "@/components/chat/agent-mark";
import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { Pagination } from "@/components/data-display/pagination";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Panel } from "@/components/shared/panel";
import { EmptyState, ErrorState, errorMessage, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/field";
import { useAgents, useDeleteAgent } from "@/features/agents/api";
import { summarizeConfig } from "@/features/agents/params";
import { formatRelative } from "@/lib/utils/format";
import type { AgentRead } from "@/types/api";

const LIMIT = 20;

export function AgentsListPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const offset = Math.max(0, Number(searchParams.get("offset") ?? 0) || 0);
  const [filter, setFilter] = useState("");
  const agents = useAgents({ limit: LIMIT, offset });
  const [toDelete, setToDelete] = useState<AgentRead | null>(null);
  const deleteAgent = useDeleteAgent();
  const navigate = useNavigate();

  const items = agents.data?.items ?? [];
  const needle = filter.trim().toLowerCase();
  const visible = needle
    ? items.filter((a) => [a.name, a.description ?? "", a.provider, a.model].some((v) => v.toLowerCase().includes(needle)))
    : items;

  const confirmDelete = () => {
    if (!toDelete) return;
    deleteAgent.mutate(toDelete.id, {
      onSuccess: () => {
        toast.success(`Deleted ${toDelete.name}`, { description: "Its executions were deleted; its tasks were kept and are now unassigned." });
        setToDelete(null);
      },
      onError: (error) => toast.error("Could not delete the agent", { description: errorMessage(error) }),
    });
  };

  return (
    <>
      <TopBar
        crumbs={[{ label: "Agents" }]}
        actions={
          <Button variant="primary" asChild>
            <Link to="/agents/new">
              <Plus /> New agent
            </Link>
          </Button>
        }
      />
      <PageBody>
        <PageHeading title="Agents" description="Reusable configurations: provider, model, instructions and generation parameters." />

        <Panel
          title={
            <div className="relative w-64 max-w-full font-normal">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-fg-3" aria-hidden />
              <Input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter agents on this page"
                aria-label="Filter agents on this page"
                className="pl-8"
              />
            </div>
          }
          footer={agents.data && agents.data.total > 0 && (
            <Pagination
              offset={offset}
              limit={LIMIT}
              total={agents.data.total}
              noun="agents"
              onOffsetChange={(next) => setSearchParams(next ? { offset: String(next) } : {})}
            />
          )}
        >
          {agents.isPending ? (
            <TableSkeleton columns={5} />
          ) : agents.isError ? (
            <ErrorState error={agents.error} onRetry={() => void agents.refetch()} />
          ) : agents.data.total === 0 ? (
            <EmptyState
              icon={Bot}
              title="No agents yet"
              description="An agent bundles a model, a system prompt and generation parameters. You chat with agents."
              action={
                <Button variant="primary" asChild>
                  <Link to="/agents/new"><Plus /> New agent</Link>
                </Button>
              }
            />
          ) : visible.length === 0 ? (
            <EmptyState icon={Search} title="No matches on this page" description={`Nothing here matches “${filter}”.`} />
          ) : (
            <Table>
              <THead>
                <Th>Name</Th>
                <Th>Provider</Th>
                <Th>Model</Th>
                <Th className="max-md:hidden">Parameters</Th>
                <Th align="right">Updated</Th>
                <Th className="w-12"><span className="sr-only">Actions</span></Th>
              </THead>
              <TBody>
                {visible.map((agent) => (
                  <Tr key={agent.id} to={`/agents/${agent.id}`}>
                    <Td className="max-w-80">
                      <Link to={`/agents/${agent.id}`} className="inline-flex items-center gap-2.5 font-medium hover:underline">
                        <AgentMark id={agent.id} name={agent.name} />
                        {agent.name}
                      </Link>
                      {agent.description && <p className="truncate text-[12px] text-fg-3">{agent.description}</p>}
                    </Td>
                    <Td mono>{agent.provider}</Td>
                    <Td mono>{agent.model}</Td>
                    <Td mono className="max-md:hidden">{summarizeConfig(agent.config)}</Td>
                    <Td mono align="right" title={agent.updated_at}>{formatRelative(agent.updated_at)}</Td>
                    <Td className="pr-2">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${agent.name}`}>
                            <MoreHorizontal />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent>
                          <DropdownMenuItem onSelect={() => navigate(`/agents/${agent.id}/edit`)}>
                            <Pencil /> Edit configuration
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem destructive onSelect={() => setToDelete(agent)}>
                            <Trash2 /> Delete
                          </DropdownMenuItem>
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

      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title={`Delete ${toDelete?.name ?? "agent"}?`}
        description="The agent and all its executions are removed permanently. Tasks assigned to it are kept and become unassigned. Not possible while one of its executions is queued or running."
        confirmLabel="Delete agent"
        pending={deleteAgent.isPending}
        onConfirm={confirmDelete}
      />
    </>
  );
}
