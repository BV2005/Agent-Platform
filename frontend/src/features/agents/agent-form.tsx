import { zodResolver } from "@hookform/resolvers/zod";
import { X } from "lucide-react";
import { useMemo, useState, type KeyboardEvent } from "react";
import { useForm, useWatch, type Resolver, type UseFormRegister } from "react-hook-form";
import { Link } from "react-router-dom";
import { z } from "zod";

import { FormSection } from "@/components/shared/form-section";
import { Notice } from "@/components/shared/states";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { describeRule, findModel, modelLabel } from "@/features/models/api";
import { ApiError } from "@/lib/api/client";
import { formatCompactTokens, formatNumber } from "@/lib/utils/format";
import type { AgentConfig, AgentCreate, AgentRead, ModelRead, ParameterRule } from "@/types/api";

/** Limits from app/schemas/agent.py. */
const LIMITS = { name: 120, description: 2000, systemPrompt: 20000 } as const;

/** A parameter as the form holds it: text for numbers, choices and text; a list; or on/off. */
type ParamValue = string | string[];

const optionalNumber = (min: number, max: number, integer = false) =>
  z
    .string()
    .trim()
    .refine((v) => v === "" || !Number.isNaN(Number(v)), "Enter a number.")
    .refine((v) => v === "" || !integer || Number.isInteger(Number(v)), "Enter a whole number.")
    .refine((v) => v === "" || (Number(v) >= min && Number(v) <= max), `Must be between ${min} and ${formatNumber(max)}.`);

/** One parameter's check, from the model's rule (the server checks the same rule again). */
function ruleSchema(rule: ParameterRule): z.ZodType<ParamValue> {
  switch (rule.type) {
    case "integer":
    case "number":
      return optionalNumber(rule.min ?? Number.NEGATIVE_INFINITY, rule.max ?? Number.POSITIVE_INFINITY, rule.type === "integer")
        .refine((v) => v === "" || rule.min == null || Number(v) >= rule.min, `At least ${rule.min}.`)
        .refine((v) => v === "" || rule.max == null || Number(v) <= rule.max, `At most ${rule.max}.`);
    case "choice":
      return z.string().refine((v) => v === "" || (rule.choices ?? []).includes(v), "Choose one of the options.");
    case "string_list":
      return rule.max_items ? z.array(z.string().min(1)).max(rule.max_items, `At most ${rule.max_items}.`) : z.array(z.string().min(1));
    default:
      return z.string();
  }
}

function buildSchema(model: ModelRead | undefined) {
  const params = Object.fromEntries(Object.entries(model?.parameters ?? {}).map(([name, rule]) => [name, ruleSchema(rule)]));
  return z.object({
    name: z.string().trim().min(1, "Name is required.").max(LIMITS.name, `At most ${LIMITS.name} characters.`),
    description: z.string().max(LIMITS.description, `At most ${LIMITS.description} characters.`),
    provider: z.string().min(1, "Choose a provider."),
    model: z.string().min(1, "Choose a model."),
    system_prompt: z.string().max(LIMITS.systemPrompt, `At most ${formatNumber(LIMITS.systemPrompt)} characters.`),
    // Hidden (and not sent) for ChatGPT-plan models, so not checked for them.
    max_tokens: model?.access === "chatgpt" ? z.string() : optionalNumber(1, model?.max_output_tokens ?? 1_000_000, true),
    params: z.object(params).passthrough(),
  });
}

export interface AgentFormValues {
  name: string;
  description: string;
  provider: string;
  model: string;
  system_prompt: string;
  max_tokens: string;
  params: Record<string, ParamValue>;
}

/** A stored config value as form text. */
function toParamValue(value: AgentConfig[string]): ParamValue {
  if (Array.isArray(value)) return value;
  if (value == null) return "";
  return String(value);
}

function toValues(agent: AgentRead | undefined, models: ModelRead[]): AgentFormValues {
  const fallback = models.find((m) => m.provider_configured) ?? models[0];
  const { max_tokens, ...rest } = agent?.config ?? {};
  return {
    name: agent?.name ?? "",
    description: agent?.description ?? "",
    provider: agent?.provider ?? fallback?.provider ?? "",
    model: agent?.model ?? fallback?.model ?? "",
    system_prompt: agent?.system_prompt ?? "",
    max_tokens: max_tokens == null ? "" : String(max_tokens),
    params: Object.fromEntries(Object.entries(rest).map(([k, v]) => [k, toParamValue(v)])),
  };
}

/** A form value in the type its rule asks for; undefined when left empty. */
function fromParamValue(value: ParamValue | undefined, rule: ParameterRule): AgentConfig[string] {
  if (value === undefined) return undefined;
  if (Array.isArray(value)) return value.length ? value : undefined;
  if (value === "") return undefined;
  if (rule.type === "number" || rule.type === "integer") return Number(value);
  if (rule.type === "boolean") return value === "true";
  return value;
}

/**
 * Request body. Every parameter the model has no rule for, and every empty one, is sent as
 * null so an edit clears it (the API merges config updates into the stored config).
 */
function toBody(values: AgentFormValues, model: ModelRead | undefined, previous: AgentConfig | undefined): AgentCreate {
  const rules = model?.parameters ?? {};
  // ChatGPT-plan models take no output limit: always cleared for them.
  const limit = model?.access !== "chatgpt" && values.max_tokens !== "" ? Number(values.max_tokens) : null;
  const config: AgentConfig = { max_tokens: limit };
  for (const key of Object.keys(previous ?? {})) if (key !== "max_tokens") config[key] = null;
  for (const [name, rule] of Object.entries(rules)) config[name] = fromParamValue(values.params[name], rule) ?? null;
  return {
    name: values.name.trim(),
    description: values.description.trim() || null,
    provider: values.provider,
    model: values.model,
    system_prompt: values.system_prompt.trim() ? values.system_prompt : null,
    config,
  };
}

interface AgentFormProps {
  formId: string;
  agent?: AgentRead;
  models: ModelRead[];
  onSubmit: (body: AgentCreate) => Promise<unknown>;
}

export function AgentForm({ formId, agent, models, onSubmit }: AgentFormProps) {
  const form = useForm<AgentFormValues>({
    // The max_tokens bound depends on the chosen model, so build the schema per validation.
    resolver: (values, context, options) =>
      (zodResolver(buildSchema(findModel(models, values.provider, values.model))) as unknown as Resolver<AgentFormValues>)(values, context, options),
    defaultValues: toValues(agent, models),
    mode: "onTouched",
  });
  const { register, handleSubmit, setValue, setError, control, formState } = form;
  const { errors } = formState;
  const [formError, setFormError] = useState<string | null>(null);

  const [provider, model, description, systemPrompt, params] = useWatch({
    control,
    name: ["provider", "model", "description", "system_prompt", "params"],
  });

  const selected = findModel(models, provider, model);

  const providers = useMemo(() => [...new Set(models.map((m) => m.provider))], [models]);
  const providerModels = models.filter((m) => m.provider === provider);
  const rules = Object.entries(selected?.parameters ?? {});
  // Saved parameters the chosen model has no rule for: saving clears them.
  const dropped = Object.keys(agent?.config ?? {}).filter((k) => k !== "max_tokens" && !selected?.parameters[k]);

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await onSubmit(toBody(values, selected, agent?.config));
    } catch (error) {
      if (error instanceof ApiError) {
        const fields = error.fieldErrors();
        let mapped = false;
        for (const [path, message] of Object.entries(fields)) {
          const key = path.replace(/^config\./, "");
          if (key === "max_tokens" || key in values) {
            setError(key as keyof AgentFormValues, { message });
            mapped = true;
          } else if (selected?.parameters[key]) {
            setError(`params.${key}`, { message });
            mapped = true;
          }
        }
        if (!mapped) setFormError(error.message);
      } else {
        setFormError("Could not save the agent.");
      }
    }
  });

  const describedBy = (name: string) => (errors[name as keyof AgentFormValues] ? `${name}-error` : `${name}-hint`);

  return (
    <form id={formId} onSubmit={submit} noValidate className="space-y-4">
      {formError && (
        <div role="alert" className="rounded-md border border-st-failed/40 bg-st-failed/10 px-4 py-3 text-st-failed">
          {formError}
        </div>
      )}

      <FormSection title="Identity" description="How this agent appears in lists and on tasks.">
        <Field label="Name" htmlFor="name" error={errors.name?.message}>
          <Input id="name" autoFocus={!agent} placeholder="release-bot" aria-invalid={!!errors.name} aria-describedby={describedBy("name")} {...register("name")} />
        </Field>
        <Field
          label="Description"
          htmlFor="description"
          hint="Optional."
          error={errors.description?.message}
          counter={`${description.length} / ${formatNumber(LIMITS.description)}`}
        >
          <Textarea id="description" rows={2} placeholder="What this agent is for" aria-invalid={!!errors.description} {...register("description")} />
        </Field>
      </FormSection>

      <FormSection title="Model" description="The provider and model every run of this agent uses.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Provider" htmlFor="provider" error={errors.provider?.message}>
            <Select
              id="provider"
              {...register("provider", {
                onChange: (event: { target: { value: string } }) => {
                  const first = models.find((m) => m.provider === event.target.value);
                  setValue("model", first?.model ?? "", { shouldValidate: true });
                },
              })}
            >
              {providers.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Model" htmlFor="model" error={errors.model?.message}>
            <Select id="model" {...register("model")}>
              {providerModels.map((m) => (
                <option key={m.model} value={m.model}>
                  {m.model}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {selected && (
          <p className="tabular-nums text-[12px] text-fg-3">
            {formatCompactTokens(selected.context_window)} context · {formatCompactTokens(selected.max_output_tokens)} max output
          </p>
        )}
        {models.length === 0 && (
          <Notice tone="warning">
            Your model catalog is empty. <Link to="/models" className="underline underline-offset-2">Add or sync models</Link> first.
          </Notice>
        )}
        {selected && !selected.provider_configured && (
          <Notice tone="warning">
            <span className="tabular-nums">{selected.provider}</span> is not configured on this server. You can save the agent, but its runs will fail until
            the server has credentials for this provider.
          </Notice>
        )}
      </FormSection>

      <FormSection title="Instructions" description="System prompt sent with every run.">
        <Field
          label="System prompt"
          htmlFor="system_prompt"
          hint="Optional."
          error={errors.system_prompt?.message}
          counter={`${formatNumber(systemPrompt.length)} / ${formatNumber(LIMITS.systemPrompt)}`}
        >
          <Textarea
            id="system_prompt"
            rows={9}
            className="tabular-nums text-[12.5px]"
            placeholder="You are a careful assistant that…"
            aria-invalid={!!errors.system_prompt}
            {...register("system_prompt")}
          />
        </Field>
      </FormSection>

      <FormSection
        title="Generation parameters"
        description={
          selected ? (
            <>
              What <span className="tabular-nums">{modelLabel(selected)}</span> allows, set on the <Link to="/models" className="underline underline-offset-2">Models</Link> page. Leave
              a field empty for the provider default.
            </>
          ) : undefined
        }
      >
        {dropped.length > 0 && (
          <Notice tone="warning">
            This model has no rule for {dropped.map((k, i) => <span key={k} className="tabular-nums">{i ? ", " : ""}{k}</span>)}: saving removes{" "}
            {dropped.length === 1 ? "it" : "them"} from this agent.
          </Notice>
        )}
        <div className="grid gap-4 sm:grid-cols-3">
          {selected?.access === "chatgpt" ? (
            <p className="text-[12.5px] text-fg-2 sm:col-span-3">
              This model runs on your ChatGPT plan, which sets its own limits: it takes no parameters.
            </p>
          ) : (
            <Field
              label="Max tokens"
              htmlFor="max_tokens"
              hint={selected?.max_output_tokens ? `≤ ${formatNumber(selected.max_output_tokens)}` : "Whole number"}
              error={errors.max_tokens?.message}
            >
              <Input id="max_tokens" inputMode="numeric" placeholder="default" className="tabular-nums" aria-invalid={!!errors.max_tokens} {...register("max_tokens")} />
            </Field>
          )}
          {rules
            .filter(([, rule]) => rule.type !== "string_list")
            .map(([name, rule]) => (
              <RuleField key={`${model}/${name}`} name={name} rule={rule} error={errors.params?.[name]?.message} register={register} />
            ))}
        </div>
        {rules
          .filter(([, rule]) => rule.type === "string_list")
          .map(([name, rule]) => (
            <ListInput
              key={`${model}/${name}`}
              name={name}
              maxItems={rule.max_items ?? null}
              value={Array.isArray(params?.[name]) ? (params[name] as string[]) : []}
              error={errors.params?.[name]?.message}
              onChange={(next) => setValue(`params.${name}`, next, { shouldDirty: true, shouldValidate: true })}
            />
          ))}
      </FormSection>
    </form>
  );
}

const label = (name: string) => name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, " ");

function RuleField({
  name,
  rule,
  error,
  register,
}: {
  name: string;
  rule: ParameterRule;
  error: string | undefined;
  register: UseFormRegister<AgentFormValues>;
}) {
  const id = `param-${name}`;
  const field = register(`params.${name}`);
  return (
    <Field label={label(name)} htmlFor={id} hint={describeRule(rule)} error={error}>
      {rule.type === "choice" || rule.type === "boolean" ? (
        <Select id={id} aria-invalid={!!error} {...field}>
          <option value="">Default</option>
          {(rule.type === "boolean" ? ["true", "false"] : rule.choices ?? []).map((choice) => (
            <option key={choice} value={choice}>
              {rule.type === "boolean" ? (choice === "true" ? "On" : "Off") : choice}
            </option>
          ))}
        </Select>
      ) : (
        <Input
          id={id}
          inputMode={rule.type === "string" ? "text" : "decimal"}
          placeholder="default"
          className="tabular-nums"
          aria-invalid={!!error}
          {...field}
        />
      )}
    </Field>
  );
}

function ListInput({
  name,
  maxItems,
  value,
  error,
  onChange,
}: {
  name: string;
  maxItems: number | null;
  value: string[];
  error: string | undefined;
  onChange: (next: string[]) => void;
}) {
  const [draft, setDraft] = useState("");
  const full = maxItems != null && value.length >= maxItems;
  const id = `param-${name}-input`;
  const add = () => {
    const next = draft.trim();
    if (!next || value.includes(next) || full) return;
    onChange([...value, next]);
    setDraft("");
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      add();
    } else if (event.key === "Backspace" && !draft && value.length) {
      onChange(value.slice(0, -1));
    }
  };
  return (
    <Field label={label(name)} htmlFor={id} hint={`Press Enter to add${maxItems ? ` · up to ${maxItems}` : ""}`} error={error}>
      <div className="flex min-h-9 flex-wrap items-center gap-1.5 rounded-sm border border-line bg-surface px-1.5 py-1">
        {value.map((item) => (
          <span key={item} className="inline-flex items-center gap-1 rounded-sm border border-line-strong bg-raised px-1.5 py-0.5 tabular-nums text-[12px]">
            {item}
            <button type="button" onClick={() => onChange(value.filter((s) => s !== item))} aria-label={`Remove ${item}`} className="text-fg-3 hover:text-fg">
              <X className="size-3" />
            </button>
          </span>
        ))}
        <input
          id={id}
          value={draft}
          disabled={full}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          onBlur={add}
          placeholder={full ? "" : "Add…"}
          className="h-6 min-w-24 flex-1 bg-transparent px-1 tabular-nums text-[12.5px] outline-none placeholder:text-fg-3 disabled:cursor-not-allowed"
        />
      </div>
    </Field>
  );
}
