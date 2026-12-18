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
import type { UserRead } from "@/types/api";

export function SettingsPage() {
  const { user } = useAuth();
  return (
    <>
      <TopBar crumbs={[{ label: "Settings" }]} />
      <PageBody narrow>
        <PageHeading title="Settings" description="Your account, password, API access and session." />
        {user ? (
          <div className="space-y-4">
            <ProfileSection user={user} />
            <PasswordSection />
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
