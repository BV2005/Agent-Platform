import { Boxes, MoreHorizontal, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Panel } from "@/components/shared/panel";
import { EmptyState, errorMessage, ErrorState, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { describeRule, useDeleteModel, useModels, useProviders, useSyncModels } from "@/features/models/api";
import { ModelEditorDialog } from "@/features/models/model-editor-dialog";
import { useAuth } from "@/lib/auth/auth-context";
import { cn } from "@/lib/utils/cn";
import { formatCompactTokens } from "@/lib/utils/format";
import type { Credential, ModelRead, ProviderRead } from "@/types/api";

const CREDENTIAL_LABEL: Record<Credential, string> = { api_key: "API key", console: "Console sign-in", chatgpt: "ChatGPT sign-in" };

export function ModelsPage() {
  const models = useModels();
  const providers = useProviders();
  const [editing, setEditing] = useState<ModelRead | "new" | null>(null);
  const [deleting, setDeleting] = useState<ModelRead | null>(null);
  const remove = useDeleteModel();

  const confirmDelete = async () => {
    if (!deleting) return;
    try {
      await remove.mutateAsync(deleting.id);
      toast.success(`${deleting.model} deleted`);
      setDeleting(null);
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  return (
    <>
      <TopBar
        crumbs={[{ label: "Models" }]}
        actions={
          <Button variant="primary" size="sm" onClick={() => setEditing("new")}>
            <Plus /> Add model
          </Button>
        }
      />
      <PageBody>
        <PageHeading
          title="Models"
          description="Your model catalog. Agents can use these models, and only with the parameters each one allows."
        />

        <div className="mb-6 grid gap-3 sm:grid-cols-2">
          {providers.isPending
            ? [0, 1].map((i) => <Skeleton key={i} className="h-[92px] rounded-md" />)
            : (providers.data ?? []).map((p) => <ProviderCard key={p.name} provider={p} count={models.data?.filter((m) => m.provider === p.name).length ?? 0} />)}
        </div>

        <Panel>
          {models.isPending ? (
            <TableSkeleton rows={3} columns={6} />
          ) : models.isError ? (
            <ErrorState error={models.error} onRetry={() => void models.refetch()} />
          ) : models.data.length === 0 ? (
            <EmptyState
              icon={Boxes}
              title="No models yet"
              description="Sync from a provider above to add the models your account can use, or add one by hand."
              action={
                <Button onClick={() => setEditing("new")}>
                  <Plus /> Add model
                </Button>
              }
            />
          ) : (
            <Table>
              <THead>
                <Th>Model</Th>
                <Th>Provider</Th>
                <Th align="right" className="max-sm:hidden">Context</Th>
                <Th align="right" className="max-sm:hidden">Max output</Th>
                <Th className="max-md:hidden">Parameters agents may set</Th>
                <Th align="right" className="max-lg:hidden">Used by</Th>
                <Th align="right"><span className="sr-only">Actions</span></Th>
              </THead>
              <TBody>
                {models.data.map((m) => (
                  <Tr key={m.id}>
                    <Td>
                      <div className="text-fg">{m.display_name || m.model}</div>
                      {m.display_name && <div className="tabular-nums text-[12px] text-fg-3">{m.model}</div>}
                    </Td>
                    <Td>
                      <span className="tabular-nums">{m.provider}</span>
                      {!m.provider_configured && <div className="text-[12px] text-st-pending">Not configured</div>}
                    </Td>
                    <Td mono align="right" className="max-sm:hidden">{formatCompactTokens(m.context_window)}</Td>
                    <Td mono align="right" className="max-sm:hidden">{formatCompactTokens(m.max_output_tokens)}</Td>
                    <Td className="max-md:hidden">
                      <div className="flex flex-wrap gap-1">
                        {Object.keys(m.parameters).length === 0 && <span className="text-[12.5px] text-fg-3">{m.access === "chatgpt" ? "None (ChatGPT plan)" : "max_tokens only"}</span>}
                        {Object.entries(m.parameters).map(([name, rule]) => (
                          <span
                            key={name}
                            title={describeRule(rule)}
                            className="rounded-sm border border-line-strong bg-raised px-1.5 py-px tabular-nums text-[11.5px] text-fg-2"
                          >
                            {name}
                          </span>
                        ))}
                      </div>
                    </Td>
                    <Td mono align="right" className="max-lg:hidden">
                      {m.agents_using === 0 ? <span className="text-fg-3">—</span> : `${m.agents_using} ${m.agents_using === 1 ? "agent" : "agents"}`}
                    </Td>
                    <Td align="right">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${m.model}`}>
                            <MoreHorizontal />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent>
                          <DropdownMenuItem onSelect={() => setEditing(m)}>
                            <Pencil /> Edit
                          </DropdownMenuItem>
                          <DropdownMenuItem destructive disabled={m.agents_using > 0} onSelect={() => setDeleting(m)}>
                            <Trash2 /> {m.agents_using > 0 ? "In use: can’t delete" : "Delete"}
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          )}
        </Panel>
      </PageBody>

      <ModelEditorDialog
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
        model={editing === "new" || editing === null ? undefined : editing}
      />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete ${deleting?.model ?? "model"}?`}
        description="Agents can no longer be set to this model. You can add it again later by sync or by hand."
        confirmLabel="Delete model"
        pending={remove.isPending}
        onConfirm={() => void confirmDelete()}
      />
    </>
  );
}

function ProviderCard({ provider, count }: { provider: ProviderRead; count: number }) {
  const sync = useSyncModels();
  const { user } = useAuth();
  const isAnthropic = provider.name === "anthropic";
  const isOpenAI = provider.name === "openai";
  const chosen: Credential = (isAnthropic ? user?.anthropic_auth : isOpenAI ? user?.openai_auth : undefined) ?? "api_key";
  const hasChoice = isAnthropic || isOpenAI;
  const chosenMissing = hasChoice && provider.configured && !provider.credentials.includes(chosen);

  const run = async () => {
    try {
      const result = await sync.mutateAsync(provider.name);
      toast.success(
        result.added || result.updated
          ? `${provider.name}: ${result.added} added, ${result.updated} updated`
          : `${provider.name} listed no models`,
      );
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  return (
    <div className="flex items-start justify-between gap-3 rounded-md border border-line bg-surface px-4 py-3">
      <div className="min-w-0 space-y-1">
        <div className="flex items-baseline gap-2">
          <span className="tabular-nums text-[13.5px] font-medium">{provider.name}</span>
          <span className="tabular-nums text-[12px] text-fg-3">{count} in your catalog</span>
        </div>
        <div className={cn("flex items-center gap-1.5 text-[12.5px]", provider.configured && !chosenMissing ? "text-st-completed" : "text-st-pending")}>
          <span aria-hidden className="size-1.5 rounded-full bg-current" />
          {!provider.configured
            ? "Not configured on this server"
            : hasChoice
              ? chosenMissing
                ? `Your choice, ${CREDENTIAL_LABEL[chosen]}, isn’t set up here`
                : `Using ${CREDENTIAL_LABEL[chosen]}`
              : "Configured"}
        </div>
        {hasChoice && (
          <p className="text-[12px] text-fg-3">
            Change it in <Link to="/settings" className="underline underline-offset-2 hover:text-fg">Settings</Link>.
          </p>
        )}
        {isOpenAI && (
          <p className="text-[12px] text-fg-3">
            {chosen === "chatgpt"
              ? "Sync adds the models your ChatGPT plan offers."
              : "Sync adds chat models by id; fill in their limits and parameters."}
          </p>
        )}
      </div>
      <Button size="sm" loading={sync.isPending} disabled={!provider.configured || chosenMissing} onClick={() => void run()}>
        <RefreshCw /> Sync
      </Button>
    </div>
  );
}
