import { useQueryClient } from "@tanstack/react-query";
import { PlayCircle, RefreshCw, Search } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { Pagination } from "@/components/data-display/pagination";
import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { Panel } from "@/components/shared/panel";
import { EmptyState, ErrorState, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { useExecutions } from "@/features/executions/api";
import { ExecutionsTable } from "@/features/executions/execution-bits";
import { queryKeys } from "@/lib/api/query-keys";
import { cn } from "@/lib/utils/cn";
import type { ExecutionStatus } from "@/types/api";

const LIMIT = 25;

type Filter = "all" | "active" | "completed" | "failed";
const FILTERS: Array<{ key: Filter; label: string; statuses?: readonly ExecutionStatus[] }> = [
  { key: "all", label: "All" },
  { key: "active", label: "Active", statuses: ["created", "running"] },
  { key: "completed", label: "Completed", statuses: ["completed"] },
  { key: "failed", label: "Failed / cancelled", statuses: ["failed", "cancelled"] },
];

function isFilter(value: string | null): value is Filter {
  return FILTERS.some((f) => f.key === value);
}

export function ExecutionsPage() {
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawFilter = searchParams.get("filter");
  const filter: Filter = isFilter(rawFilter) ? rawFilter : "all";
  const offset = Math.max(0, Number(searchParams.get("offset") ?? 0) || 0);
  const statuses = FILTERS.find((f) => f.key === filter)!.statuses;
  const executions = useExecutions({ limit: LIMIT, offset, status: statuses });
  const [search, setSearch] = useState("");

  const page = executions.data;
  const items = page?.items ?? [];
  const counts = page?.status_counts;
  const live = counts ? counts.created + counts.running > 0 : false;
  const countFor = (f: (typeof FILTERS)[number]): number | undefined =>
    counts && (f.statuses ? f.statuses.reduce((sum, s) => sum + counts[s], 0) : Object.values(counts).reduce((a, b) => a + b, 0));
  const needle = search.trim().toLowerCase();
  const rows = needle
    ? items.filter((e) =>
        [e.task_name, e.model ?? "", e.response_model ?? "", e.agent_name ?? "", `#${e.execution_id}`, e.error?.code ?? ""].some((v) =>
          v.toLowerCase().includes(needle),
        ),
      )
    : items;

  const setFilter = (next: Filter) => setSearchParams(next === "all" ? {} : { filter: next });
  const setOffset = (next: number) =>
    setSearchParams({ ...(filter !== "all" && { filter }), ...(next > 0 && { offset: String(next) }) });
  const refresh = () => void qc.invalidateQueries({ queryKey: queryKeys.executions.all });

  return (
    <>
      <TopBar
        crumbs={[{ label: "Run history" }]}
        actions={
          <>
            {live && (
              <span className="flex items-center gap-1.5 text-[12px] text-fg-3">
                <span aria-hidden className="size-1.5 animate-pulse-dot rounded-full bg-st-running" /> Auto-refresh
              </span>
            )}
            <Button variant="ghost" onClick={refresh} loading={executions.isFetching && !executions.isPending}>
              {!(executions.isFetching && !executions.isPending) && <RefreshCw />} Refresh
            </Button>
          </>
        }
      />
      <PageBody>
        <PageHeading title="Run history" description="Every message sent to your agents, across all chats, newest first." />
        <Panel
          title={
            <div role="radiogroup" aria-label="Filter by status" className="flex rounded-sm border border-line bg-code p-0.5 font-normal">
              {FILTERS.map((f) => (
                <button
                  key={f.key}
                  role="radio"
                  aria-checked={filter === f.key}
                  onClick={() => setFilter(f.key)}
                  className={cn("h-6 rounded-[3px] px-2.5 text-[12px] transition-colors", filter === f.key ? "bg-raised font-medium text-fg shadow-sm" : "text-fg-2 hover:text-fg")}
                >
                  {f.label} <span className="ml-1 tabular-nums text-fg-3">{countFor(f) ?? "–"}</span>
                </button>
              ))}
            </div>
          }
          actions={
            <div className="relative w-56 max-sm:hidden">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-fg-3" aria-hidden />
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Filter this page" aria-label="Filter this page by task or model" className="pl-8" />
            </div>
          }
          footer={
            page &&
            page.total > 0 && (
              <Pagination offset={offset} limit={LIMIT} total={page.total} onOffsetChange={setOffset} noun="executions" />
            )
          }
        >
          {executions.isPending ? (
            <TableSkeleton columns={6} />
          ) : executions.isError ? (
            <ErrorState error={executions.error} onRetry={refresh} />
          ) : page && page.total === 0 && filter === "all" ? (
            <EmptyState
              icon={PlayCircle}
              title="No runs yet"
              description="Send a message in a chat. Each one is recorded here with its answer, errors and token usage."
              action={<Button asChild size="sm"><Link to="/tasks">Go to tasks</Link></Button>}
            />
          ) : rows.length === 0 ? (
            <EmptyState icon={Search} title="Nothing matches" description={offset > 0 && items.length === 0 ? "This page is past the end." : "Try another filter."} />
          ) : (
            <ExecutionsTable executions={rows} showTask />
          )}
        </Panel>
      </PageBody>
    </>
  );
}
