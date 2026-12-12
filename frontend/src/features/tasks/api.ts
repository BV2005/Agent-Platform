import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { tasksApi } from "@/lib/api/endpoints";
import { notAbout, queryKeys } from "@/lib/api/query-keys";
import type { TaskCreate, TaskListParams, TaskUpdate } from "@/types/api";

/** Tasks are returned newest first (by id). */
export function useTasks(params: TaskListParams, options?: { refetchInterval?: number | false; pollWhileLive?: number }) {
  return useQuery({
    queryKey: queryKeys.tasks.list(params),
    queryFn: ({ signal }) => tasksApi.list(params, signal),
    placeholderData: keepPreviousData,
    // pollWhileLive: poll at this interval only while a listed task has an answer in progress.
    refetchInterval: (query) =>
      options?.pollWhileLive && query.state.data?.items.some((t) => t.status === "in_progress")
        ? options.pollWhileLive
        : (options?.refetchInterval ?? false),
  });
}

export function useTask(id: number, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: queryKeys.tasks.detail(id),
    queryFn: ({ signal }) => tasksApi.get(id, signal),
    enabled: id > 0,
    refetchInterval: options?.refetchInterval,
  });
}

export function useCreateTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TaskCreate) => tasksApi.create(body),
    onSuccess: () => Promise.all([qc.invalidateQueries({ queryKey: queryKeys.tasks.all }), qc.invalidateQueries({ queryKey: queryKeys.agents.all })]),
  });
}

export function useUpdateTask(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TaskUpdate) => tasksApi.update(id, body),
    onSuccess: (task) => {
      qc.setQueryData(queryKeys.tasks.detail(id), task);
      return Promise.all([qc.invalidateQueries({ queryKey: queryKeys.tasks.all }), qc.invalidateQueries({ queryKey: queryKeys.agents.all })]);
    },
  });
}

export function useDeleteTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => tasksApi.remove(id),
    onSuccess: (_, id) =>
      Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.tasks.all, predicate: notAbout(id) }),
        qc.invalidateQueries({ queryKey: queryKeys.agents.all }),
        qc.invalidateQueries({ queryKey: queryKeys.executions.all, predicate: notAbout(id) }),
      ]),
  });
}
