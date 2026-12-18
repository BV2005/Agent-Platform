import { ArrowLeft, KeyRound, LogIn, RefreshCw, Unplug } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";

import { errorMessage, Notice } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/field";
import {
  connectionSummary,
  MANAGE_USAGE_URL,
  useDisconnect,
  useSaveApiKey,
  useStartSignIn,
  useSyncProvider,
} from "@/features/providers/api";
import { cn } from "@/lib/utils/cn";
import type { ProviderStatus } from "@/types/api";

/** Which screen of the dialog is showing. */
export type ConnectStep = "auto" | "choose" | "api_key";

interface ConnectDialogProps {
  provider: ProviderStatus | undefined;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Start on the method choice even when connected (Reconnect from the warning page). */
  initialStep?: ConnectStep;
}

export function ConnectDialog({ provider, open, onOpenChange, initialStep = "auto" }: ConnectDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open && provider && <ConnectBody key={provider.name} provider={provider} initialStep={initialStep} onClose={() => onOpenChange(false)} />}
    </Dialog>
  );
}

function ConnectBody({ provider, initialStep, onClose }: { provider: ProviderStatus; initialStep: ConnectStep; onClose: () => void }) {
  const [step, setStep] = useState<ConnectStep>(initialStep);
  const connectedView = step === "auto" && provider.state !== "not_connected";
  const view = connectedView ? "connected" : step === "api_key" ? "api_key" : "choose";

  const title =
    view === "connected" ? provider.label : view === "api_key" ? `Connect ${provider.label} with an API key` : `Connect ${provider.label}`;
  const description =
    view === "connected"
      ? connectionSummary(provider)
      : view === "api_key"
        ? "Your key is checked with OpenAI, then stored encrypted on this server. Usage is billed to your OpenAI API account."
        : provider.state === "not_connected"
          ? "Choose how this app reaches your OpenAI models. You can switch later."
          : "Connecting a different way replaces your current connection.";

  return (
    <DialogContent title={title} description={description}>
      {!provider.available ? (
        <Notice tone="warning">Connecting OpenAI is turned off on this server: set TOKEN_ENCRYPTION_KEY to turn it on.</Notice>
      ) : view === "connected" ? (
        <ConnectedView provider={provider} onSwitch={() => setStep("choose")} onClose={onClose} />
      ) : view === "api_key" ? (
        <ApiKeyForm provider={provider} onBack={() => setStep("choose")} onDone={() => setStep("auto")} />
      ) : (
        <ChooseMethod provider={provider} onApiKey={() => setStep("api_key")} onBack={provider.state !== "not_connected" ? () => setStep("auto") : undefined} />
      )}
    </DialogContent>
  );
}

// ---------------------------------------------------------------------------- method choice
function ChooseMethod({ provider, onApiKey, onBack }: { provider: ProviderStatus; onApiKey: () => void; onBack?: () => void }) {
  const start = useStartSignIn();
  const pending = provider.sign_in.state === "pending";

  const signIn = () => {
    // Open the tab now (inside the click) so the browser doesn't block it, then point it at OpenAI.
    const tab = window.open("about:blank", "_blank");
    start.mutate(provider.name, {
      onSuccess: ({ authorize_url }) => {
        if (tab) tab.location.href = authorize_url;
        else window.location.assign(authorize_url);
      },
      onError: (error) => {
        tab?.close();
        toast.error("Could not start signing in", { description: errorMessage(error) });
      },
    });
  };

  return (
    <div className="space-y-3">
      <MethodOption
        icon={KeyRound}
        title="Use API key"
        detail="Paste a key from your OpenAI API account. Runs are billed to that account, and every chat model the key can use is listed."
        onClick={onApiKey}
        disabled={pending}
      />
      <MethodOption
        icon={LogIn}
        title="Continue with ChatGPT"
        detail="Sign in to your ChatGPT account in a new tab. Runs count against your ChatGPT plan, and only models your plan offers are listed."
        onClick={signIn}
        loading={start.isPending}
        disabled={pending}
      />
      {pending && (
        <div role="status" className="flex items-center gap-2 rounded-md border border-line bg-raised px-3 py-2.5 text-[13px] text-fg-2">
          <RefreshCw className="size-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
          Waiting for you to finish signing in on the OpenAI tab…
        </div>
      )}
      {provider.sign_in.state === "failed" && provider.sign_in.message && <Notice tone="warning">{provider.sign_in.message}</Notice>}
      <p className="text-[12px] text-fg-3">The ChatGPT sign-in page must open on the same computer as this server.</p>
      {onBack && (
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft /> Back
        </Button>
      )}
    </div>
  );
}

function MethodOption({
  icon: Icon,
  title,
  detail,
  onClick,
  loading,
  disabled,
}: {
  icon: typeof KeyRound;
  title: string;
  detail: string;
  onClick: () => void;
  loading?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || loading}
      className={cn(
        "flex w-full items-start gap-3 rounded-md border border-line px-3.5 py-3 text-left transition-colors",
        "hover:border-accent/60 hover:bg-accent/5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
        "disabled:cursor-not-allowed disabled:opacity-60",
      )}
    >
      <Icon className={cn("mt-0.5 size-4 shrink-0 text-accent", loading && "animate-pulse")} aria-hidden />
      <span className="space-y-0.5">
        <span className="block text-[13.5px] font-medium">{title}</span>
        <span className="block text-[12.5px] text-fg-2">{detail}</span>
      </span>
    </button>
  );
}

// ---------------------------------------------------------------------------------- API key
function ApiKeyForm({ provider, onBack, onDone }: { provider: ProviderStatus; onBack: () => void; onDone: () => void }) {
  const id = useId();
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useSaveApiKey();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!key.trim()) return setError("Paste your OpenAI API key.");
    save.mutate(
      { provider: provider.name, apiKey: key.trim() },
      {
        onSuccess: () => {
          toast.success("OpenAI connected with your API key");
          onDone();
        },
        onError: (e) => setError(errorMessage(e)),
      },
    );
  };

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {error && (
        <div role="alert" className="rounded-md border border-st-failed/40 bg-st-failed/10 px-3 py-2 text-[13px] text-st-failed">
          {error}
        </div>
      )}
      <Field label="API key" htmlFor={`${id}-key`} hint="Create one at platform.openai.com/api-keys. It is never shown again here.">
        <Input
          id={`${id}-key`}
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder="sk-…"
          value={key}
          onChange={(e) => setKey(e.target.value)}
          className="tabular-nums"
          autoFocus
        />
      </Field>
      <div className="flex items-center justify-between gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onBack} disabled={save.isPending}>
          <ArrowLeft /> Back
        </Button>
        <Button type="submit" variant="primary" loading={save.isPending}>
          {save.isPending ? "Checking key…" : "Connect"}
        </Button>
      </div>
    </form>
  );
}

// -------------------------------------------------------------------------------- connected
function ConnectedView({ provider, onSwitch, onClose }: { provider: ProviderStatus; onSwitch: () => void; onClose: () => void }) {
  const navigate = useNavigate();
  const sync = useSyncProvider();
  const disconnect = useDisconnect();
  const [confirming, setConfirming] = useState(false);
  const expired = provider.state === "expired";
  const inUse = provider.agents.length > 0;
  const warningPage = `/models/${provider.name}/disconnect`;

  const refresh = () =>
    sync.mutate(provider.name, {
      onSuccess: (result) =>
        toast.success(result.added ? `${result.added} new ${result.added === 1 ? "model" : "models"} added` : "Your models are up to date"),
      onError: (error) => toast.error("Could not refresh models", { description: errorMessage(error) }),
    });

  const leave = (then: () => void) => {
    // Agents use these models: show what would stop working first.
    if (inUse) {
      onClose();
      navigate(warningPage);
    } else then();
  };

  if (confirming) {
    return (
      <div className="space-y-4">
        <p className="text-[13px] text-fg-2">
          Your saved key or ChatGPT tokens are deleted from this server, and your OpenAI models are hidden until you connect again.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setConfirming(false)} disabled={disconnect.isPending}>Cancel</Button>
          <Button
            variant="danger"
            loading={disconnect.isPending}
            onClick={() =>
              disconnect.mutate(provider.name, {
                onSuccess: () => {
                  toast.success("OpenAI disconnected");
                  onClose();
                },
                onError: (error) => toast.error(errorMessage(error)),
              })
            }
          >
            Disconnect
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {expired ? (
        <Notice tone="warning">Your ChatGPT sign-in expired or was revoked. Sign in again to keep running OpenAI agents.</Notice>
      ) : (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13px]">
          <dt className="text-fg-3">Method</dt>
          <dd>{provider.method === "chatgpt" ? "ChatGPT plan" : "API key"}</dd>
          <dt className="text-fg-3">{provider.method === "chatgpt" ? "Account" : "Key"}</dt>
          <dd className="tabular-nums">
            {provider.method === "chatgpt" ? provider.account_email ?? "ChatGPT account" : `…${provider.key_hint ?? ""}`}
          </dd>
          <dt className="text-fg-3">Agents</dt>
          <dd>{inUse ? `${provider.agents.length} ${provider.agents.length === 1 ? "agent uses" : "agents use"} these models` : "None yet"}</dd>
          {provider.method === "chatgpt" && (
            <>
              <dt className="text-fg-3">Usage</dt>
              <dd>
                <a href={MANAGE_USAGE_URL} target="_blank" rel="noreferrer" className="underline underline-offset-2 hover:text-fg">
                  Manage usage
                </a>
              </dd>
            </>
          )}
        </dl>
      )}
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
        {expired ? (
          <Button variant="primary" onClick={onSwitch}>
            <LogIn /> Reconnect
          </Button>
        ) : (
          <Button loading={sync.isPending} onClick={refresh}>
            <RefreshCw /> Refresh models
          </Button>
        )}
        <Button variant="ghost" onClick={() => leave(onSwitch)}>
          Switch method
        </Button>
        <Button variant="danger-ghost" className="ml-auto" onClick={() => leave(() => setConfirming(true))}>
          <Unplug /> Disconnect
        </Button>
      </div>
    </div>
  );
}
