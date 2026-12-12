import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LogOut } from "lucide-react";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { FormSection } from "@/components/shared/form-section";
import { errorMessage, Notice } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import { usersApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import { useAuth } from "@/lib/auth/auth-context";
import { tokenStore } from "@/lib/auth/token-store";
import { formatDateTime } from "@/lib/utils/format";
import { newPassword } from "@/features/auth/password";
import { useProviders } from "@/features/models/api";
import { cn } from "@/lib/utils/cn";
import {
  useChatGPTStatus,
  useDisconnectChatGPT,
  useStartChatGPTSignIn,
  MANAGE_USAGE_URL,
  hasSeenChatGPTNotice,
} from "@/features/chatgpt/api";
import { ChatGPTFirstUseDialog } from "@/features/chatgpt/first-use-dialog";
import type { AnthropicAuth, OpenAIAuth, UserRead } from "@/types/api";

export function SettingsPage() {
  const { user } = useAuth();
  return (
    <>
      <TopBar crumbs={[{ label: "Settings" }]} />
      <PageBody narrow>
        <PageHeading title="Settings" description="Your account, password, model credentials and session." />
        {user ? (
          <div className="space-y-4">
            <ProfileSection user={user} />
            <PasswordSection />
            <AnthropicCredentialSection user={user} />
            <OpenAICredentialSection user={user} />
            <ApiAccessSection />
            <SessionSection />
            <DangerZone email={user.email} />
          </div>
        ) : (
          <div className="space-y-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40 w-full rounded-md" />)}</div>
        )}
      </PageBody>
    </>
  );
}

// ----------------------------------------------------------------------------------- profile
const profileSchema = z.object({
  full_name: z.string().trim().max(255, "At most 255 characters."),
  email: z.email("Enter a valid email address."),
});
type ProfileValues = z.infer<typeof profileSchema>;

function ProfileSection({ user }: { user: UserRead }) {
  const qc = useQueryClient();
  const form = useForm<ProfileValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: { full_name: user.full_name ?? "", email: user.email },
  });
  const { register, handleSubmit, reset, setError, formState: { errors, isDirty } } = form;
  useEffect(() => reset({ full_name: user.full_name ?? "", email: user.email }), [user, reset]);

  const save = useMutation({
    mutationFn: (values: ProfileValues) =>
      usersApi.update({
        email: values.email,
        // An empty field clears the name: the API stores null for it.
        full_name: values.full_name.trim() || null,
      }),
    onSuccess: (updated) => {
      qc.setQueryData(queryKeys.me, updated);
      toast.success("Profile saved");
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) setError("email", { message: "Another account already uses this email." });
      else {
        const fields = error instanceof ApiError ? error.fieldErrors() : {};
        if (fields.email) setError("email", { message: fields.email });
        else if (fields.full_name) setError("full_name", { message: fields.full_name });
        else toast.error("Could not save your profile", { description: errorMessage(error) });
      }
    },
  });

  return (
    <form onSubmit={handleSubmit((v) => save.mutate(v))} noValidate>
      <FormSection
        title="Profile"
        description={<>Member since <span className="tabular-nums">{formatDateTime(user.created_at).slice(0, 10)}</span>.</>}
        footer={<Button variant="primary" type="submit" loading={save.isPending} disabled={!isDirty}>Save profile</Button>}
      >
        <Field label="Full name" htmlFor="full_name" error={errors.full_name?.message}>
          <Input id="full_name" autoComplete="name" aria-invalid={!!errors.full_name} {...register("full_name")} />
        </Field>
        <Field label="Email" htmlFor="email" hint="Used to sign in." error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" aria-invalid={!!errors.email} {...register("email")} />
        </Field>
      </FormSection>
    </form>
  );
}

// ---------------------------------------------------------------------------------- password
const passwordSchema = z
  .object({ current_password: z.string().min(1, "Enter your current password."), new_password: newPassword, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { path: ["confirm"], message: "Passwords don't match." })
  .refine((v) => v.new_password !== v.current_password, { path: ["new_password"], message: "Must differ from your current password." });
type PasswordValues = z.infer<typeof passwordSchema>;

function PasswordSection() {
  const { endSession } = useAuth();
  const { register, handleSubmit, setError, formState: { errors } } = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: "", new_password: "", confirm: "" },
  });
  const change = useMutation({
    mutationFn: (v: PasswordValues) => usersApi.changePassword({ current_password: v.current_password, new_password: v.new_password }),
    // Changing the password revokes every token, including this one.
    onSuccess: () => endSession("Password changed. Sign in with your new password."),
    onError: (error) => {
      if (error instanceof ApiError && error.status === 400) setError("current_password", { message: error.message });
      else {
        const fields = error instanceof ApiError ? error.fieldErrors() : {};
        if (fields.new_password) setError("new_password", { message: fields.new_password });
        else toast.error("Could not change the password", { description: errorMessage(error) });
      }
    },
  });

  return (
    <form onSubmit={handleSubmit((v) => change.mutate(v))} noValidate>
      <FormSection
        title="Password"
        description="Changing it signs you out everywhere, including this browser."
        footer={<Button type="submit" loading={change.isPending}>Change password</Button>}
      >
        <Field label="Current password" htmlFor="current_password" error={errors.current_password?.message}>
          <Input id="current_password" type="password" autoComplete="current-password" aria-invalid={!!errors.current_password} {...register("current_password")} />
        </Field>
        <Field label="New password" htmlFor="new_password" hint="At least 8 characters, with a letter and a digit." error={errors.new_password?.message}>
          <Input id="new_password" type="password" autoComplete="new-password" aria-invalid={!!errors.new_password} {...register("new_password")} />
        </Field>
        <Field label="Confirm new password" htmlFor="confirm" error={errors.confirm?.message}>
          <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...register("confirm")} />
        </Field>
      </FormSection>
    </form>
  );
}

// -------------------------------------------------------------------------------- api access
function ApiAccessSection() {
  const [session] = useState(() => tokenStore.get());
  const [now] = useState(() => Date.now());
  const minutesLeft = session ? Math.max(0, Math.round((session.expiresAt - now) / 60_000)) : 0;
  return (
    <FormSection title="API access" description="How to call the API from scripts.">
      <Notice>
        <span className="flex items-start gap-2">
          <KeyRound className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          <span>
            Personal API keys aren’t available yet. Authenticate with the access token from{" "}
            <span className="tabular-nums text-fg">POST /api/v1/auth/login</span>. Tokens are short-lived and can’t be refreshed.
          </span>
        </span>
      </Notice>
      <pre className="overflow-x-auto rounded-sm border border-line bg-code px-3 py-2 tabular-nums text-[12px] text-fg-2">Authorization: Bearer &lt;access_token&gt;</pre>
      {session && <p className="text-[12px] text-fg-3">This browser’s session expires in about <span className="tabular-nums">{minutesLeft} min</span>.</p>}
    </FormSection>
  );
}

// ------------------------------------------------------------------------ model credentials
const CREDENTIALS: Array<{ value: AnthropicAuth; label: string; detail: string }> = [
  { value: "api_key", label: "API key", detail: "The server’s ANTHROPIC_API_KEY." },
  {
    value: "console",
    label: "Console sign-in",
    detail: "The Claude Console account signed in on the server with ant auth login. Usage is billed to that Console organization.",
  },
];

function AnthropicCredentialSection({ user }: { user: UserRead }) {
  const qc = useQueryClient();
  const providers = useProviders();
  const anthropic = providers.data?.find((p) => p.name === "anthropic");
  const available = new Set(anthropic?.credentials ?? []);
  const save = useMutation({
    mutationFn: (value: AnthropicAuth) => usersApi.update({ anthropic_auth: value }),
    onSuccess: (updated) => {
      qc.setQueryData(queryKeys.me, updated);
      toast.success("Anthropic credential saved");
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  return (
    <FormSection
      title="Anthropic credentials"
      description="Which server credential runs your Anthropic agents and model sync. Claude Pro and Max subscriptions can’t be used here."
    >
      <fieldset className="space-y-2" disabled={save.isPending}>
        <legend className="sr-only">Anthropic credential</legend>
        {CREDENTIALS.map((option) => {
          const ready = available.has(option.value);
          // Shows the choice being saved at once; falls back to the saved value if saving fails.
          const checked = (save.isPending ? save.variables : user.anthropic_auth) === option.value;
          return (
            <label
              key={option.value}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5 transition-colors",
                checked ? "border-accent/60 bg-accent/5" : "border-line hover:border-line-strong",
              )}
            >
              <input
                type="radio"
                name="anthropic_auth"
                value={option.value}
                checked={checked}
                onChange={() => save.mutate(option.value)}
                className="mt-1 accent-[var(--color-accent)]"
              />
              <span className="space-y-0.5">
                <span className="flex items-center gap-2 text-[13.5px] font-medium">
                  {option.label}
                  {providers.isSuccess && (
                    <span className={cn("text-[12px] font-normal", ready ? "text-st-completed" : "text-st-pending")}>
                      {ready ? "Set up on this server" : "Not set up on this server"}
                    </span>
                  )}
                </span>
                <span className="block text-[12.5px] text-fg-2">{option.detail}</span>
              </span>
            </label>
          );
        })}
      </fieldset>
      {providers.isSuccess && !available.has(user.anthropic_auth) && (
        <Notice tone="warning">Your choice isn’t set up on this server, so Anthropic runs will fail until it is, or until you pick the other one.</Notice>
      )}
    </FormSection>
  );
}

const OPENAI_CREDENTIALS: Array<{ value: OpenAIAuth; label: string; detail: string }> = [
  { value: "api_key", label: "API key", detail: "The server’s OPENAI_API_KEY. Usage is billed to that API account." },
  {
    value: "chatgpt",
    label: "ChatGPT sign-in",
    detail: "Your own ChatGPT account. Runs count against your ChatGPT plan, and only models your plan offers can be used.",
  },
];

function OpenAICredentialSection({ user }: { user: UserRead }) {
  const qc = useQueryClient();
  const providers = useProviders();
  const openai = providers.data?.find((p) => p.name === "openai");
  const available = new Set<string>(openai?.credentials ?? []);
  const save = useMutation({
    mutationFn: (value: OpenAIAuth) => usersApi.update({ openai_auth: value }),
    onSuccess: (updated) => {
      qc.setQueryData(queryKeys.me, updated);
      // The models list shows the models for the chosen credential.
      void qc.invalidateQueries({ queryKey: queryKeys.models });
      toast.success("OpenAI credential saved");
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const choice = save.isPending && save.variables ? save.variables : user.openai_auth;

  return (
    <FormSection
      title="OpenAI credentials"
      description="Which credential runs your OpenAI agents and model sync: the server’s API key, or your own ChatGPT plan."
    >
      <fieldset className="space-y-2" disabled={save.isPending}>
        <legend className="sr-only">OpenAI credential</legend>
        {OPENAI_CREDENTIALS.map((option) => {
          const ready = available.has(option.value);
          const checked = choice === option.value;
          return (
            <label
              key={option.value}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5 transition-colors",
                checked ? "border-accent/60 bg-accent/5" : "border-line hover:border-line-strong",
              )}
            >
              <input
                type="radio"
                name="openai_auth"
                value={option.value}
                checked={checked}
                onChange={() => save.mutate(option.value)}
                className="mt-1 accent-[var(--color-accent)]"
              />
              <span className="space-y-0.5">
                <span className="flex items-center gap-2 text-[13.5px] font-medium">
                  {option.label}
                  {providers.isSuccess && (
                    <span className={cn("text-[12px] font-normal", ready ? "text-st-completed" : "text-st-pending")}>
                      {ready ? (option.value === "chatgpt" ? "Available on this server" : "Set up on this server") : "Not set up on this server"}
                    </span>
                  )}
                </span>
                <span className="block text-[12.5px] text-fg-2">{option.detail}</span>
              </span>
            </label>
          );
        })}
      </fieldset>
      {providers.isSuccess && !available.has(user.openai_auth) && (
        <Notice tone="warning">Your choice isn’t set up on this server, so OpenAI runs will fail until it is, or until you pick the other one.</Notice>
      )}
      {choice === "chatgpt" && <ChatGPTAccount userId={user.id} />}
    </FormSection>
  );
}

function ChatGPTAccount({ userId }: { userId: number }) {
  const status = useChatGPTStatus();
  const start = useStartChatGPTSignIn();
  const disconnect = useDisconnectChatGPT();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [noticeClosed, setNoticeClosed] = useState(false);
  const data = status.data;
  const connected = data?.connected ?? false;
  // The one-time notice, the first time this user is signed in here.
  const notice = connected && !noticeClosed && !hasSeenChatGPTNotice(userId);

  const signIn = () => {
    // Open the tab now (inside the click) so the browser doesn't block it, then point it at OpenAI.
    const tab = window.open("about:blank", "_blank");
    start.mutate(undefined, {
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

  if (status.isPending) return <Skeleton className="h-14 w-full" />;
  if (status.isError) return <Notice tone="warning">Could not load your ChatGPT sign-in: {errorMessage(status.error)}</Notice>;
  if (!data?.available) {
    return <Notice tone="warning">Sign in with ChatGPT is turned off on this server: set TOKEN_ENCRYPTION_KEY to turn it on.</Notice>;
  }

  return (
    <div className="space-y-3 rounded-md border border-line px-3 py-3">
      {connected ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-0.5">
            <p className="text-[13.5px] font-medium">Signed in with ChatGPT</p>
            <p className="text-[12.5px] text-fg-2">
              {data.account_email ?? "ChatGPT account"} ·{" "}
              <a href={MANAGE_USAGE_URL} target="_blank" rel="noreferrer" className="underline underline-offset-2 hover:text-fg">
                Manage usage
              </a>
            </p>
          </div>
          <Button onClick={() => setConfirmOpen(true)}>Disconnect</Button>
        </div>
      ) : (
        <div className="space-y-2">
          <p className="text-[12.5px] text-fg-2">
            {data.needs_sign_in
              ? "Your ChatGPT sign-in expired or was revoked. Sign in again to keep using your plan."
              : "Sign in with your ChatGPT account. OpenAI opens in a new tab; it must be on the same computer as this server."}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" loading={start.isPending} onClick={signIn}>
              Continue with ChatGPT
            </Button>
            {data.sign_in.state === "pending" && (
              <span role="status" className="text-[12.5px] text-fg-2">Waiting for you to finish in the other tab…</span>
            )}
          </div>
          {data.sign_in.state === "failed" && data.sign_in.message && (
            <Notice tone="warning">{data.sign_in.message}</Notice>
          )}
        </div>
      )}
      <ConfirmDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title="Disconnect ChatGPT?"
        description="Your ChatGPT tokens are deleted from this server, and OpenAI agents on your plan stop working until you sign in again. To remove this app from your ChatGPT account too, do it in ChatGPT’s settings."
        confirmLabel="Disconnect"
        pending={disconnect.isPending}
        onConfirm={() =>
          disconnect.mutate(undefined, {
            onSuccess: () => {
              setConfirmOpen(false);
              toast.success("ChatGPT disconnected");
            },
            onError: (error) => toast.error(errorMessage(error)),
          })
        }
      />
      <ChatGPTFirstUseDialog userId={userId} open={notice} onClose={() => setNoticeClosed(true)} />
    </div>
  );
}

// ----------------------------------------------------------------------------------- session
function SessionSection() {
  const { logout } = useAuth();
  const [pending, setPending] = useState(false);
  return (
    <FormSection title="Session" description="Signing out revokes this browser's token on the server.">
      <div>
        <Button loading={pending} onClick={() => { setPending(true); void logout(); }}>
          <LogOut /> Sign out of this browser
        </Button>
      </div>
    </FormSection>
  );
}

// ------------------------------------------------------------------------------- danger zone
function DangerZone({ email }: { email: string }) {
  const { endSession } = useAuth();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const remove = useMutation({
    mutationFn: () => usersApi.remove(),
    onSuccess: () => endSession("Your account was deleted."),
    onError: (error) => toast.error("Could not delete the account", { description: errorMessage(error) }),
  });
  return (
    <FormSection title="Danger zone" tone="danger" description="Irreversible actions.">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-fg-2">Delete your account with all of its agents, tasks and executions.</p>
        <Button variant="danger" onClick={() => { setTyped(""); setOpen(true); }}>Delete account</Button>
      </div>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Delete your account?"
        description="This permanently deletes your account, agents, tasks and executions. It cannot be undone."
        confirmLabel="Delete account"
        pending={remove.isPending}
        onConfirm={() => typed === email && remove.mutate()}
      >
        <Field label={<>Type <span className="tabular-nums">{email}</span> to confirm</>} htmlFor="confirm-email">
          <Input id="confirm-email" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
        </Field>
        {typed && typed !== email && <p className="mt-2 text-[12px] text-fg-3">The email doesn’t match yet.</p>}
      </ConfirmDialog>
    </FormSection>
  );
}
