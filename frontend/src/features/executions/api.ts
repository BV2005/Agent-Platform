import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { executionsApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import {
  ACTIVE_EXECUTION_STATUSES,
  type ExecutionListParams,
  type ExecutionPage,
  type ExecutionRead,
  type ExecutionStatus,
  type PageParams,
} from "@/types/api";

/** How often views poll while a run is queued or running (the API has no push channel). */
export const ACTIVE_POLL_MS = 2_000;

export function isActive(status: ExecutionStatus): boolean {
  return ACTIVE_EXECUTION_STATUSES.includes(status);
}

function hasActive(page: ExecutionPage | undefined): boolean {
  return page?.items.some((e) => isActive(e.status)) ?? false;
}

/** One page of a task's executions (summaries), newest first. Polls while any on it is active. */
export function useTaskExecutions(taskId: number, params: PageParams) {
  return useQuery({
    queryKey: queryKeys.executions.forTask(taskId, params),
    queryFn: ({ signal }) => executionsApi.listForTask(taskId, params, signal),
    // Keep the previous page on screen while the next loads, but never another task's runs.
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[2] === taskId ? previous : undefined),
    refetchInterval: (query) => (hasActive(query.state.data) ? ACTIVE_POLL_MS : false),
  });
}

/**
 * One page of the caller's executions across all tasks (summaries), newest first: a single
 * request however many tasks there are. Polls while any run is active anywhere.
 */
export function useExecutions(params: ExecutionListParams) {
  return useQuery({
    queryKey: queryKeys.executions.list(params),
    queryFn: ({ signal }) => executionsApi.list(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => {
      const counts = query.state.data?.status_counts;
      return counts && counts.created + counts.running > 0 ? ACTIVE_POLL_MS * 2 : false;
    },
  });
}

/** One execution. Polls until it reaches a final state. */
export function useExecution(id: number) {
  return useQuery({
    queryKey: queryKeys.executions.detail(id),
    queryFn: ({ signal }) => executionsApi.get(id, signal),
    refetchInterval: (query) => (query.state.data && isActive(query.state.data.status) ? ACTIVE_POLL_MS : false),
  });
}

export function useCreateExecution(taskId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (inputPrompt: string) => executionsApi.create(taskId, { input_prompt: inputPrompt }),
    onSuccess: (execution: ExecutionRead) => {
      qc.setQueryData(queryKeys.executions.detail(execution.execution_id), execution);
      return Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.executions.all }),
        qc.invalidateQueries({ queryKey: queryKeys.tasks.all }),
      ]);
    },
  });
}
