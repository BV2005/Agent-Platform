import type { AgentConfig, ParameterValue } from "@/types/api";

/** A parameter value as text: lists joined, booleans as on/off. */
export function formatParam(value: ParameterValue | null | undefined): string {
  if (value == null) return "—";
  if (Array.isArray(value)) return value.length ? value.join("  ") : "—";
  if (typeof value === "boolean") return value ? "on" : "off";
  return String(value);
}

/** The set parameters other than max_tokens, in a stable order. */
export function configEntries(config: AgentConfig): Array<[string, ParameterValue]> {
  return Object.entries(config)
    .filter((entry): entry is [string, ParameterValue] => entry[0] !== "max_tokens" && entry[1] != null)
    .sort(([a], [b]) => a.localeCompare(b));
}

/** Compact parameter summary, e.g. "temperature 0.2 · effort high · max 2048". */
export function summarizeConfig(config: AgentConfig): string {
  const parts = configEntries(config).map(([name, value]) =>
    Array.isArray(value) ? `${value.length} ${name}` : `${name} ${formatParam(value)}`,
  );
  if (config.max_tokens != null) parts.push(`max ${config.max_tokens}`);
  return parts.join(" · ") || "defaults";
}
