import type { ExecutionListParams, PageParams, TaskListParams } from "@/types/api";

/** Query keys in one place so mutations can invalidate precisely. */
export const queryKeys = {
  me: ["me"] as const,
  health: ["health"] as const,
  models: ["models"] as const,
  providers: ["models", "providers"] as const,
  chatgpt: ["chatgpt"] as const,

  agents: {
    all: ["agents"] as const,
    list: (params: PageParams) => ["agents", "list", params] as const,
    detail: (id: number) => ["agents", "detail", id] as const,
    tasks: (id: number, params: TaskListParams) => ["agents", "detail", id, "tasks", params] as const,
  },

  tasks: {
    all: ["tasks"] as const,
    list: (params: TaskListParams) => ["tasks", "list", params] as const,
    detail: (id: number) => ["tasks", "detail", id] as const,
  },

  executions: {
    all: ["executions"] as const,
    list: (params: ExecutionListParams) => ["executions", "list", params] as const,
    forTask: (taskId: number, params: PageParams) => ["executions", "task", taskId, params] as const,
    detail: (id: number) => ["executions", "detail", id] as const,
  },
};

/**
 * Query filter predicate that skips queries about a deleted entity (`[root, "detail" | "task", id, ...]`),
 * so invalidating after a delete doesn't refetch them into a 404 while the page is still mounted.
 */
export const notAbout =
  (id: number) =>
  ({ queryKey }: { queryKey: readonly unknown[] }): boolean =>
    !((queryKey[1] === "detail" || queryKey[1] === "task") && queryKey[2] === id);
