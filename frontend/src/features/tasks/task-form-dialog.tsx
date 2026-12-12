import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { useAllAgents } from "@/features/agents/api";
import { ApiError } from "@/lib/api/client";
import { formatNumber } from "@/lib/utils/format";
import type { TaskCreate, TaskRead } from "@/types/api";

/** Limits from app/schemas/task.py. */
const schema = z.object({
  name: z.string().trim().min(1, "Name is required.").max(200, "At most 200 characters."),
  description: z.string().max(10_000, "At most 10,000 characters."),
  agent_id: z.string(),
});
type Values = z.infer<typeof schema>;

interface TaskFormDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  task?: TaskRead;
  /** Preselected agent for a new task. */
  defaultAgentId?: number;
  pending: boolean;
  onSubmit: (body: TaskCreate) => Promise<unknown>;
}

export function TaskFormDialog({ open, onOpenChange, task, defaultAgentId, pending, onSubmit }: TaskFormDialogProps) {
  const editing = task !== undefined;
  return (
    <Dialog open={open} onOpenChange={(next) => !pending && onOpenChange(next)}>
      <DialogContent
        title={editing ? "Edit chat" : "New chat"}
        description={editing ? "Rename the chat or change who answers new messages." : "Name the chat and choose who answers."}
        footer={
          <>
            <DialogClose asChild>
              <Button variant="ghost" disabled={pending}>Cancel</Button>
            </DialogClose>
            <Button variant="primary" type="submit" form="task-form" loading={pending}>
              {editing ? "Save changes" : "Create task"}
            </Button>
          </>
        }
      >
        {/* Dialog content unmounts when closed, so the form starts fresh on every open. */}
        <TaskForm task={task} defaultAgentId={defaultAgentId} onSubmit={onSubmit} />
      </DialogContent>
    </Dialog>
  );
}

function TaskForm({ task, defaultAgentId, onSubmit }: Pick<TaskFormDialogProps, "task" | "defaultAgentId" | "onSubmit">) {
  const agents = useAllAgents();
  const { register, handleSubmit, setError, control, formState: { errors } } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: task?.name ?? "",
      description: task?.description ?? "",
      agent_id: String(task?.agent_id ?? defaultAgentId ?? ""),
    },
  });
  const [formError, setFormError] = useState<string | null>(null);
  const description = useWatch({ control, name: "description" });
  // Controlled: the agent options load after the form mounts, and an uncontrolled select would
  // then show "No agent" while still holding the task's real agent.
  const agentId = useWatch({ control, name: "agent_id" });
  const currentAgent = task?.agent_id ?? defaultAgentId;
  const agentMissing = currentAgent != null && agents.isSuccess && !agents.data.some((a) => a.id === currentAgent);

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await onSubmit({
        name: values.name.trim(),
        description: values.description.trim() || null,
        agent_id: values.agent_id ? Number(values.agent_id) : null,
      });
    } catch (error) {
      const fields = error instanceof ApiError ? error.fieldErrors() : {};
      const known = (["name", "description", "agent_id"] as const).filter((k) => fields[k]);
      known.forEach((k) => setError(k, { message: fields[k] }));
      if (!known.length) setFormError(error instanceof Error ? error.message : "Could not save the task.");
    }
  });

  return (
    <form id="task-form" onSubmit={submit} noValidate className="space-y-4">
      {formError && <p role="alert" className="rounded-sm border border-st-failed/40 bg-st-failed/10 px-3 py-2 text-st-failed">{formError}</p>}
      <Field label="Name" htmlFor="task-name" error={errors.name?.message}>
        <Input id="task-name" autoFocus placeholder="Generate weekly changelog digest" aria-invalid={!!errors.name} {...register("name")} />
      </Field>
      <Field label="Description" htmlFor="task-description" hint="Optional." error={errors.description?.message} counter={`${formatNumber(description.length)} / 10,000`}>
        <Textarea id="task-description" rows={4} aria-invalid={!!errors.description} {...register("description")} />
      </Field>
      <Field
        label="Agent"
        htmlFor="task-agent"
        error={errors.agent_id?.message}
        hint={agents.isError ? "Couldn't load agents." : "The agent that answers new messages."}
      >
        <Select id="task-agent" disabled={agents.isPending} {...register("agent_id")} value={agentId}>
          <option value="">No agent</option>
          {agentMissing && <option value={String(currentAgent)}>Current agent</option>}
          {agents.data?.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name} ({agent.model})
            </option>
          ))}
        </Select>
      </Field>
    </form>
  );
}
