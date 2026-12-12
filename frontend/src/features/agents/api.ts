import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { agentsApi } from "@/lib/api/endpoints";
import { notAbout, queryKeys } from "@/lib/api/query-keys";
import type { AgentCreate, AgentUpdate, PageParams, TaskListParams } from "@/types/api";

export function useAgents(params: PageParams) {
  return useQuery({
    queryKey: queryKeys.agents.list(params),
    queryFn: ({ signal }) => agentsApi.list(params, signal),
    placeholderData: keepPreviousData,
  });
}

/** Every agent (the API pages at 100), for pickers and name lookups. */
export function useAllAgents() {
  return useQuery({
    queryKey: queryKeys.agents.list({ limit: 100, offset: 0 }),
    queryFn: ({ signal }) => agentsApi.list({ limit: 100, offset: 0 }, signal),
    select: (page) => page.items,
  });
}

export function useAgent(id: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: queryKeys.agents.detail(id),
    queryFn: ({ signal }) => agentsApi.get(id, signal),
    enabled: (options?.enabled ?? true) && id > 0,
  });
}

export function useAgentTasks(id: number, params: TaskListParams) {
  return useQuery({
    queryKey: queryKeys.agents.tasks(id, params),
    queryFn: ({ signal }) => agentsApi.tasks(id, params, signal),
    placeholderData: keepPreviousData,
  });
}

export function useCreateAgent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: AgentCreate) => agentsApi.create(body),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.agents.all }),
  });
}

export function useUpdateAgent(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: AgentUpdate) => agentsApi.update(id, body),
    onSuccess: (agent) => {
      qc.setQueryData(queryKeys.agents.detail(id), agent);
      return qc.invalidateQueries({ queryKey: queryKeys.agents.all });
    },
  });
}

export function useDeleteAgent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => agentsApi.remove(id),
    onSuccess: (_, id) =>
      // Tasks lose their agent (agent_id becomes null) and the agent's executions are deleted,
      // so task and execution views are stale too.
      Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.agents.all, predicate: notAbout(id) }),
        qc.invalidateQueries({ queryKey: queryKeys.tasks.all }),
        qc.invalidateQueries({ queryKey: queryKeys.executions.all }),
      ]),
  });
}
