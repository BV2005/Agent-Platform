import { Boxes, ChevronRight, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/data-display/table";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Panel } from "@/components/shared/panel";
import { EmptyState, errorMessage, ErrorState, TableSkeleton } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { describeRule, useDeleteModel, useModels } from "@/features/models/api";
import { ModelEditorDialog } from "@/features/models/model-editor-dialog";
import { connectionSummary, hasSeenChatGPTNotice, useProviders } from "@/features/providers/api";
import { ConnectDialog, type ConnectStep } from "@/features/providers/connect-dialog";
import { ChatGPTFirstUseDialog } from "@/features/providers/first-use-dialog";
import { useAuth } from "@/lib/auth/auth-context";
import { cn } from "@/lib/utils/cn";
import { formatCompactTokens } from "@/lib/utils/format";
import type { ModelRead, ProviderStatus } from "@/types/api";

export function ModelsPage() {
  const models = useModels();
  const providers = useProviders();
  const { user } = useAuth();
  const [editing, setEditing] = useState<ModelRead | null>(null);
  const [deleting, setDeleting] = useState<ModelRead | null>(null);
  const remove = useDeleteModel();
  // ?connect=openai opens that provider's dialog; &step=choose starts on the method choice.
  const [params, setParams] = useSearchParams();
  const connecting = providers.data?.find((p) => p.name === params.get("connect"));
  const step = (params.get("step") === "choose" ? "choose" : "auto") satisfies ConnectStep;
  const openConnect = (name: string | null) => setParams(name ? { connect: name } : {}, { replace: true });
  // The one-time ChatGPT plan notice, the first time this user is connected that way here.
  const [noticeClosed, setNoticeClosed] = useState(false);
  const onPlan = providers.data?.some((p) => p.method === "chatgpt" && p.state === "connected") ?? false;
  const notice = !!user && onPlan && !noticeClosed && !hasSeenChatGPTNotice(user.id);
  const anyConnected = providers.data?.some((p) => p.state !== "not_connected") ?? false;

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
      <TopBar crumbs={[{ label: "Models" }]} />
      <PageBody>
        <PageHeading
          title="Models"
          description="Connect a provider to retrieve the models your account can use. Agents can use them with only the parameters each one allows."
        />

        <section aria-labelledby="providers-heading" className="mb-6 space-y-2">
          <h2 id="providers-heading" className="text-[13.5px] font-medium">Providers</h2>
          {providers.isPending ? (
            <Skeleton className="h-[68px] rounded-md" />
          ) : providers.isError ? (
            <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />
          ) : (
            <ul className="space-y-2">
              {providers.data.map((p) => (
                <li key={p.name}>
                  <ProviderRow provider={p} count={models.data?.filter((m) => m.provider === p.name).length ?? 0} onOpen={() => openConnect(p.name)} />
                </li>
              ))}
            </ul>
          )}
        </section>

        <Panel>
          {models.isPending ? (
            <TableSkeleton rows={3} columns={6} />
          ) : models.isError ? (
            <ErrorState error={models.error} onRetry={() => void models.refetch()} />
          ) : models.data.length === 0 ? (
            <EmptyState
              icon={Boxes}
              title={anyConnected ? "No models retrieved" : "No provider connected"}
              description={
                anyConnected
                  ? "Your connection listed no chat models. Open the provider above and refresh its models."
                  : "Connect OpenAI above with your API key or ChatGPT account, and its models appear here."
              }
              action={
                anyConnected ? undefined : (
                  <Button variant="primary" onClick={() => openConnect("openai")}>Connect OpenAI</Button>
                )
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
                      {!m.provider_configured && <div className="text-[12px] text-st-pending">Reconnect needed</div>}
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

      <ModelEditorDialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)} model={editing ?? undefined} />
      <ConnectDialog provider={connecting} open={!!connecting} initialStep={step} onOpenChange={(open) => !open && openConnect(null)} />
      {user && <ChatGPTFirstUseDialog userId={user.id} open={notice && !connecting} onClose={() => setNoticeClosed(true)} />}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete ${deleting?.model ?? "model"}?`}
        description="Agents can no longer be set to this model. Refresh models on the provider to get it back."
        confirmLabel="Delete model"
        pending={remove.isPending}
        onConfirm={() => void confirmDelete()}
      />
    </>
  );
}

function ProviderRow({ provider, count, onOpen }: { provider: ProviderStatus; count: number; onOpen: () => void }) {
  const tone =
    provider.state === "connected" ? "text-st-completed" : provider.state === "expired" ? "text-st-failed" : "text-fg-3";
  return (
    <button
      type="button"
      onClick={onOpen}
      className="group flex w-full items-center justify-between gap-3 rounded-md border border-line bg-surface px-4 py-3 text-left transition-colors hover:border-line-strong hover:bg-raised focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
    >
      <span className="min-w-0 space-y-1">
        <span className="flex items-baseline gap-2">
          <span className="text-[13.5px] font-medium">{provider.label}</span>
          {provider.state !== "not_connected" && (
            <span className="tabular-nums text-[12px] text-fg-3">
              {count} {count === 1 ? "model" : "models"}
            </span>
          )}
        </span>
        <span className={cn("flex items-center gap-1.5 text-[12.5px]", tone)}>
          <span aria-hidden className="size-1.5 rounded-full bg-current" />
          {provider.sign_in.state === "pending" ? "Waiting for ChatGPT sign-in…" : connectionSummary(provider)}
        </span>
      </span>
      <span className="flex shrink-0 items-center gap-1 text-[12.5px] text-fg-2 group-hover:text-fg">
        {provider.state === "not_connected" ? "Connect" : provider.state === "expired" ? "Reconnect" : "Manage"}
        <ChevronRight className="size-4" aria-hidden />
      </span>
    </button>
  );
}
