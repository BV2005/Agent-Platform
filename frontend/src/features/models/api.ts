import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { modelsApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import type { ModelCreate, ModelRead, ModelUpdate, ParameterRule } from "@/types/api";

export function useModels() {
  return useQuery({
    queryKey: queryKeys.models,
    queryFn: ({ signal }) => modelsApi.list(signal),
    staleTime: 60_000,
  });
}

export function useProviders() {
  return useQuery({
    queryKey: queryKeys.providers,
    queryFn: ({ signal }) => modelsApi.providers(signal),
    staleTime: 5 * 60_000,
  });
}

/** Catalog changes affect agent forms and model pickers: refetch the list after each one. */
function useCatalogMutation<TArgs, TResult>(fn: (args: TArgs) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.models, exact: true }),
  });
}

export const useCreateModel = () => useCatalogMutation((body: ModelCreate) => modelsApi.create(body));
export const useUpdateModel = () =>
  useCatalogMutation(({ id, body }: { id: number; body: ModelUpdate }) => modelsApi.update(id, body));
export const useDeleteModel = () => useCatalogMutation((id: number) => modelsApi.remove(id));
export const useSyncModels = () => useCatalogMutation((provider: string) => modelsApi.sync(provider));

export function findModel(models: ModelRead[] | undefined, provider: string, model: string): ModelRead | undefined {
  return models?.find((m) => m.provider === provider && m.model === model);
}

/** The providers this server supports (the API rejects any other). */
export const PROVIDERS = [
  { value: "anthropic", label: "Anthropic" },
  { value: "openai", label: "OpenAI" },
] as const;

/** The label a model goes by: its display name, or its id. */
export function modelLabel(model: Pick<ModelRead, "display_name" | "model">): string {
  return model.display_name || model.model;
}

/** Plain-language summary of a rule, e.g. "0 – 2", "low, medium, high", "list · up to 8". */
export function describeRule(rule: ParameterRule): string {
  switch (rule.type) {
    case "integer":
    case "number": {
      const kind = rule.type === "integer" ? "whole number" : "number";
      if (rule.min != null && rule.max != null) return `${rule.min} – ${rule.max}`;
      if (rule.min != null) return `${kind} ≥ ${rule.min}`;
      if (rule.max != null) return `${kind} ≤ ${rule.max}`;
      return kind;
    }
    case "choice":
      return (rule.choices ?? []).join(", ");
    case "string_list":
      return rule.max_items ? `list · up to ${rule.max_items}` : "list";
    case "boolean":
      return "on or off";
    default:
      return "text";
  }
}
