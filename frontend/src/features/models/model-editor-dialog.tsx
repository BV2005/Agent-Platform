import { Plus, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent } from "@/components/ui/dialog";
import { Field, Input, Label, Select } from "@/components/ui/field";
import { PROVIDERS, useCreateModel, useUpdateModel } from "@/features/models/api";
import { ApiError } from "@/lib/api/client";
import type { ModelRead, ParameterRule, ParameterType } from "@/types/api";

const TYPES: Array<{ value: ParameterType; label: string }> = [
  { value: "number", label: "Number" },
  { value: "integer", label: "Whole number" },
  { value: "choice", label: "Choice" },
  { value: "string", label: "Text" },
  { value: "string_list", label: "List of text" },
  { value: "boolean", label: "On / off" },
];
const NAME = /^[a-z][a-z0-9_]{0,63}$/;
const SEND_AS = /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/;

/** One editable rule row: every field is kept as typed text until saving. */
interface RuleRow {
  key: number;
  name: string;
  type: ParameterType;
  min: string;
  max: string;
  choices: string;
  maxItems: string;
  sendAs: string;
}

interface Draft {
  provider: string;
  model: string;
  displayName: string;
  contextWindow: string;
  maxOutput: string;
  rules: RuleRow[];
}

let nextKey = 1;
const str = (n: number | null | undefined) => (n == null ? "" : String(n));

function toDraft(model: ModelRead | undefined): Draft {
  return {
    provider: model?.provider ?? "",
    model: model?.model ?? "",
    displayName: model?.display_name ?? "",
    contextWindow: str(model?.context_window),
    maxOutput: str(model?.max_output_tokens),
    rules: Object.entries(model?.parameters ?? {}).map(([name, rule]) => ({
      key: nextKey++,
      name,
      type: rule.type,
      min: str(rule.min),
      max: str(rule.max),
      choices: (rule.choices ?? []).join(", "),
      maxItems: str(rule.max_items),
      sendAs: rule.send_as ?? "",
    })),
  };
}

const emptyRule = (): RuleRow => ({ key: nextKey++, name: "", type: "number", min: "", max: "", choices: "", maxItems: "", sendAs: "" });

/** The rules as the API takes them, or the first problem found. */
function toRules(rows: RuleRow[]): { rules: Record<string, ParameterRule> } | { error: string } {
  const rules: Record<string, ParameterRule> = {};
  for (const row of rows) {
    const name = row.name.trim();
    if (!NAME.test(name)) return { error: `“${name || "(blank)"}”: names use lowercase letters, digits and _ and start with a letter.` };
    if (name === "max_tokens") return { error: "max_tokens is always accepted (up to the model's output limit) and needs no rule." };
    if (rules[name]) return { error: `“${name}” appears twice.` };
    const rule: ParameterRule = { type: row.type };
    if (row.type === "number" || row.type === "integer") {
      for (const [field, text] of [["min", row.min], ["max", row.max]] as const) {
        if (text.trim() === "") continue;
        const value = Number(text);
        if (!Number.isFinite(value)) return { error: `“${name}”: ${field} must be a number.` };
        rule[field] = value;
      }
      if (rule.min != null && rule.max != null && rule.min > rule.max) return { error: `“${name}”: min is above max.` };
    }
    if (row.type === "choice") {
      const choices = [...new Set(row.choices.split(",").map((c) => c.trim()).filter(Boolean))];
      if (!choices.length) return { error: `“${name}”: list at least one choice, separated by commas.` };
      rule.choices = choices;
    }
    if (row.type === "string_list" && row.maxItems.trim()) {
      const value = Number(row.maxItems);
      if (!Number.isInteger(value) || value < 1 || value > 100) return { error: `“${name}”: max items must be a whole number from 1 to 100.` };
      rule.max_items = value;
    }
    const sendAs = row.sendAs.trim();
    if (sendAs) {
      if (!SEND_AS.test(sendAs)) return { error: `“${name}”: “Sent as” is a dotted path such as output_config.effort.` };
      rule.send_as = sendAs;
    }
    rules[name] = rule;
  }
  return { rules };
}

function toTokens(text: string, label: string): number | null | { error: string } {
  if (text.trim() === "") return null;
  const value = Number(text);
  return Number.isInteger(value) && value >= 1 ? value : { error: `${label} must be a whole number above 0.` };
}

interface ModelEditorDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Edit this model; without it the dialog adds a new one. */
  model?: ModelRead;
}

export function ModelEditorDialog({ open, onOpenChange, model }: ModelEditorDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open && <EditorBody key={model?.id ?? "new"} model={model} onDone={() => onOpenChange(false)} />}
    </Dialog>
  );
}

function EditorBody({ model, onDone }: { model?: ModelRead; onDone: () => void }) {
  const formId = useId();
  const [draft, setDraft] = useState<Draft>(() => toDraft(model));
  const [error, setError] = useState<string | null>(null);
  const create = useCreateModel();
  const update = useUpdateModel();
  const pending = create.isPending || update.isPending;
  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }));
  const setRule = (key: number, patch: Partial<RuleRow>) =>
    setDraft((d) => ({ ...d, rules: d.rules.map((r) => (r.key === key ? { ...r, ...patch } : r)) }));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    const parsed = toRules(draft.rules);
    if ("error" in parsed) return setError(parsed.error);
    const contextWindow = toTokens(draft.contextWindow, "Context window");
    const maxOutput = toTokens(draft.maxOutput, "Max output");
    for (const value of [contextWindow, maxOutput]) if (value && typeof value === "object") return setError(value.error);
    const shared = {
      display_name: draft.displayName.trim() || null,
      context_window: contextWindow as number | null,
      max_output_tokens: maxOutput as number | null,
      parameters: parsed.rules,
    };
    try {
      if (model) {
        await update.mutateAsync({ id: model.id, body: shared });
        toast.success("Model saved");
      } else {
        if (!draft.provider.trim() || !draft.model.trim()) return setError("Provider and model id are required.");
        await create.mutateAsync({ provider: draft.provider.trim(), model: draft.model.trim(), ...shared });
        toast.success("Model added");
      }
      onDone();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save the model.");
    }
  };

  return (
    <DialogContent
      className="max-w-3xl"
      title={model ? `Edit ${model.model}` : "Add a model"}
      description={
        model
          ? "Change its limits and which parameters agents may set. The provider and model id stay fixed, because agents refer to them."
          : "Enter the model exactly as the provider names it. Agents can then use it, with only the parameters you allow below."
      }
      footer={
        <>
          <DialogClose asChild>
            <Button variant="ghost" disabled={pending}>Cancel</Button>
          </DialogClose>
          <Button type="submit" form={formId} variant="primary" loading={pending}>
            {model ? "Save model" : "Add model"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="space-y-5">
        {error && (
          <div role="alert" className="rounded-md border border-st-failed/40 bg-st-failed/10 px-3 py-2 text-[13px] text-st-failed">
            {error}
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Provider" htmlFor="m-provider">
            <Select id="m-provider" value={draft.provider} disabled={!!model} onChange={(e) => set({ provider: e.target.value })}>
              {!draft.provider && <option value="">Choose a provider</option>}
              {PROVIDERS.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </Select>
          </Field>
          <Field label="Model id" htmlFor="m-model">
            <Input id="m-model" value={draft.model} disabled={!!model} placeholder="The provider’s model id" className="tabular-nums" onChange={(e) => set({ model: e.target.value })} />
          </Field>
          <Field label="Display name" htmlFor="m-display" hint="Optional.">
            <Input id="m-display" value={draft.displayName} placeholder="Optional" onChange={(e) => set({ displayName: e.target.value })} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Context window" htmlFor="m-context" hint="Tokens">
              <Input id="m-context" inputMode="numeric" value={draft.contextWindow} className="tabular-nums" onChange={(e) => set({ contextWindow: e.target.value })} />
            </Field>
            <Field label="Max output" htmlFor="m-output" hint="Tokens">
              <Input id="m-output" inputMode="numeric" value={draft.maxOutput} className="tabular-nums" onChange={(e) => set({ maxOutput: e.target.value })} />
            </Field>
          </div>
        </div>

        <section aria-labelledby={`${formId}-rules`} className="space-y-3">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h3 id={`${formId}-rules`} className="text-[13.5px] font-medium">Parameters agents may set</h3>
              <p className="text-[12.5px] text-fg-2">
                An agent can only save parameters listed here, within these limits. max_tokens is always allowed.
              </p>
            </div>
            <Button type="button" size="sm" onClick={() => set({ rules: [...draft.rules, emptyRule()] })}>
              <Plus /> Add parameter
            </Button>
          </div>

          {draft.rules.length === 0 ? (
            <p className="rounded-md border border-dashed border-line px-4 py-5 text-center text-[13px] text-fg-3">
              No parameters: agents on this model can set only max_tokens.
            </p>
          ) : (
            <ul className="space-y-2">
              {draft.rules.map((row) => (
                <RuleEditor key={row.key} row={row} onChange={(patch) => setRule(row.key, patch)} onRemove={() => set({ rules: draft.rules.filter((r) => r.key !== row.key) })} />
              ))}
            </ul>
          )}
        </section>
      </form>
    </DialogContent>
  );
}

function RuleEditor({ row, onChange, onRemove }: { row: RuleRow; onChange: (patch: Partial<RuleRow>) => void; onRemove: () => void }) {
  const id = `rule-${row.key}`;
  const numeric = row.type === "number" || row.type === "integer";
  return (
    <li className="grid gap-2 rounded-md border border-line bg-code p-3 sm:grid-cols-[1.1fr_1fr_1.6fr_1.2fr_auto] sm:items-end">
      <div className="space-y-1">
        <Label htmlFor={`${id}-name`}>Name</Label>
        <Input id={`${id}-name`} value={row.name} placeholder="temperature" className="tabular-nums" onChange={(e) => onChange({ name: e.target.value })} />
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${id}-type`}>Type</Label>
        <Select id={`${id}-type`} value={row.type} onChange={(e) => onChange({ type: e.target.value as ParameterType })}>
          {TYPES.map((t) => (
            <option key={t.value} value={t.value}>{t.label}</option>
          ))}
        </Select>
      </div>
      <div className="space-y-1">
        {numeric ? (
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label htmlFor={`${id}-min`}>Min</Label>
              <Input id={`${id}-min`} inputMode="decimal" value={row.min} placeholder="any" className="tabular-nums" onChange={(e) => onChange({ min: e.target.value })} />
            </div>
            <div className="space-y-1">
              <Label htmlFor={`${id}-max`}>Max</Label>
              <Input id={`${id}-max`} inputMode="decimal" value={row.max} placeholder="any" className="tabular-nums" onChange={(e) => onChange({ max: e.target.value })} />
            </div>
          </div>
        ) : row.type === "choice" ? (
          <>
            <Label htmlFor={`${id}-choices`}>Choices</Label>
            <Input id={`${id}-choices`} value={row.choices} placeholder="low, medium, high" onChange={(e) => onChange({ choices: e.target.value })} />
          </>
        ) : row.type === "string_list" ? (
          <>
            <Label htmlFor={`${id}-items`}>Max items</Label>
            <Input id={`${id}-items`} inputMode="numeric" value={row.maxItems} placeholder="no limit" className="tabular-nums" onChange={(e) => onChange({ maxItems: e.target.value })} />
          </>
        ) : (
          <p className="pb-2 text-[12px] text-fg-3">No limits for this type.</p>
        )}
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${id}-send`}>Sent as</Label>
        <Input id={`${id}-send`} value={row.sendAs} placeholder={row.name || "same as name"} className="tabular-nums" onChange={(e) => onChange({ sendAs: e.target.value })} />
      </div>
      <Button type="button" variant="ghost" size="icon-sm" onClick={onRemove} aria-label={`Remove ${row.name || "parameter"}`}>
        <Trash2 />
      </Button>
    </li>
  );
}
