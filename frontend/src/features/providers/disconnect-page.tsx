import { TriangleAlert } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { errorMessage, ErrorState } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { connectionSummary, useDisconnect, useProviders } from "@/features/providers/api";

/**
 * Shown before disconnecting (or switching away from) a provider that agents use: lists those
 * agents, then lets the user disconnect anyway or reconnect instead.
 */
export function DisconnectProviderPage() {
  const { provider: name } = useParams<{ provider: string }>();
  const navigate = useNavigate();
  const providers = useProviders();
  const disconnect = useDisconnect();
  const provider = providers.data?.find((p) => p.name === name);
  const back = "/models";

  const confirm = () => {
    if (!provider) return;
    disconnect.mutate(provider.name, {
      onSuccess: () => {
        toast.success(`${provider.label} disconnected`);
        navigate(back);
      },
      onError: (error) => toast.error(errorMessage(error)),
    });
  };

  return (
    <>
      <TopBar crumbs={[{ label: "Models", to: back }, { label: "Disconnect" }]} />
      <PageBody narrow>
        {providers.isPending ? (
          <Skeleton className="h-64 w-full rounded-md" />
        ) : providers.isError ? (
          <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />
        ) : !provider || provider.state === "not_connected" ? (
          <div className="space-y-3">
            <PageHeading title="Nothing to disconnect" description="This provider isn’t connected." />
            <Button asChild><Link to={back}>Back to Models</Link></Button>
          </div>
        ) : (
          <>
            <PageHeading
              title={`Disconnect ${provider.label}?`}
              description={`Current connection: ${connectionSummary(provider)}.`}
            />
            <section className="space-y-4 rounded-md border border-line bg-surface p-5">
              <div className="flex items-start gap-3">
                <TriangleAlert className="mt-0.5 size-4 shrink-0 text-st-pending" aria-hidden />
                <div className="space-y-1">
                  <p className="text-[13.5px] font-medium">
                    {provider.agents.length === 1 ? "1 agent uses" : `${provider.agents.length} agents use`} these models
                  </p>
                  <p className="text-[13px] text-fg-2">
                    If you disconnect, they stop running until you connect again, and their models are hidden. Their chats and
                    past runs are kept. Connecting a different way can also leave them on models the new connection doesn’t
                    offer.
                  </p>
                </div>
              </div>
              {provider.agents.length > 0 && (
                <ul className="divide-y divide-line rounded-md border border-line">
                  {provider.agents.map((agent) => (
                    <li key={agent.id} className="flex items-center justify-between gap-3 px-3 py-2 text-[13px]">
                      <Link to={`/agents/${agent.id}`} className="truncate hover:underline">{agent.name}</Link>
                      <span className="shrink-0 tabular-nums text-[12px] text-fg-3">{agent.model}</span>
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-4">
                <Button variant="ghost" asChild><Link to={back}>Cancel</Link></Button>
                <Button asChild>
                  <Link to={`/models?connect=${provider.name}&step=choose`}>Reconnect</Link>
                </Button>
                <Button variant="danger" loading={disconnect.isPending} onClick={confirm}>Disconnect</Button>
              </div>
            </section>
          </>
        )}
      </PageBody>
    </>
  );
}
