import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery } from "@tanstack/react-query";
import { Eye, EyeOff } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { z } from "zod";

import { Brand } from "@/components/layout/sidebar";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { newPassword } from "@/features/auth/password";
import { ApiError } from "@/lib/api/client";
import { authApi, healthApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import { useAuth } from "@/lib/auth/auth-context";
import { cn } from "@/lib/utils/cn";

function AuthLayout({ title, subtitle, children, footer }: { title: string; subtitle: string; children: ReactNode; footer: ReactNode }) {
  const health = useQuery({ queryKey: queryKeys.health, queryFn: ({ signal }) => healthApi.ready(signal), retry: false });
  return (
    <div className="flex min-h-full flex-col bg-bg">
      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <div className="w-full max-w-[360px]">
          <Brand />
          <h1 className="mt-8 text-[20px] font-semibold tracking-tight">{title}</h1>
          <p className="mt-1 text-fg-2">{subtitle}</p>
          <div className="mt-6 rounded-md border border-line bg-surface p-6">{children}</div>
          <p className="mt-4 text-center text-fg-2">{footer}</p>
        </div>
      </main>
      <footer className="flex items-center justify-center gap-2 pb-6 tabular-nums text-[11.5px] text-fg-3">
        <span aria-hidden className={cn("size-1.5 rounded-full", health.isPending ? "bg-st-created" : health.isError ? "bg-st-failed" : "bg-st-completed")} />
        API · {health.isPending ? "checking" : health.isError ? "unreachable" : "healthy"}
      </footer>
    </div>
  );
}

function PasswordInput({ id, autoComplete, invalid, ...props }: React.InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean }) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input id={id} type={visible ? "text" : "password"} autoComplete={autoComplete} aria-invalid={invalid} className="pr-9" {...props} />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        className="absolute top-1/2 right-2 -translate-y-1/2 rounded-sm p-0.5 text-fg-3 hover:text-fg"
        aria-label={visible ? "Hide password" : "Show password"}
        aria-pressed={visible}
      >
        {visible ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
      </button>
    </div>
  );
}

// ------------------------------------------------------------------------------------- sign in
const signInSchema = z.object({
  email: z.email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password."),
});
type SignInValues = z.infer<typeof signInSchema>;

export function SignInPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/";
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<SignInValues>({
    resolver: zodResolver(signInSchema),
    defaultValues: { email: (location.state as { email?: string } | null)?.email ?? "", password: "" },
  });

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await login(values);
      navigate(from, { replace: true });
    } catch (error) {
      setFormError(error instanceof ApiError && error.status === 401 ? "Invalid email or password." : error instanceof Error ? error.message : "Sign-in failed.");
    }
  });

  return (
    <AuthLayout title="Sign in" subtitle="Chat with your agents and keep every answer." footer={<>No account? <Link to="/register" className="text-accent hover:underline">Create one</Link></>}>
      <form onSubmit={submit} noValidate className="space-y-4">
        <Field label="Email" htmlFor="email" error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" autoFocus aria-invalid={!!errors.email} {...register("email")} />
        </Field>
        <Field label="Password" htmlFor="password" error={errors.password?.message}>
          <PasswordInput id="password" autoComplete="current-password" invalid={!!errors.password} {...register("password")} />
        </Field>
        {formError && <p role="alert" className="text-[12.5px] text-st-failed">{formError}</p>}
        <Button variant="primary" type="submit" className="w-full" loading={isSubmitting}>Sign in</Button>
      </form>
    </AuthLayout>
  );
}

// ------------------------------------------------------------------------------------ register
const registerSchema = z
  .object({
    full_name: z.string().trim().max(255, "At most 255 characters."),
    email: z.email("Enter a valid email address."),
    password: newPassword,
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords don't match." });
type RegisterValues = z.infer<typeof registerSchema>;

export function RegisterPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState: { errors, isSubmitting } } = useForm<RegisterValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: { full_name: "", email: "", password: "", confirm: "" },
  });

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await authApi.register({ email: values.email, password: values.password, full_name: values.full_name.trim() || null });
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) setError("email", { message: "An account with this email already exists." });
      else if (error instanceof ApiError && Object.keys(error.fieldErrors()).length) {
        Object.entries(error.fieldErrors()).forEach(([k, message]) => k in values && setError(k as keyof RegisterValues, { message }));
      } else setFormError(error instanceof Error ? error.message : "Could not create the account.");
      return;
    }
    try {
      await login({ email: values.email, password: values.password });
      toast.success("Account created");
      navigate("/", { replace: true });
    } catch {
      navigate("/sign-in", { state: { email: values.email } });
    }
  });

  return (
    <AuthLayout title="Create an account" subtitle="Set up agents and start chatting." footer={<>Already have an account? <Link to="/sign-in" className="text-accent hover:underline">Sign in</Link></>}>
      <form onSubmit={submit} noValidate className="space-y-4">
        <Field label="Full name" htmlFor="full_name" hint="Optional." error={errors.full_name?.message}>
          <Input id="full_name" autoComplete="name" autoFocus {...register("full_name")} />
        </Field>
        <Field label="Email" htmlFor="email" error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" aria-invalid={!!errors.email} {...register("email")} />
        </Field>
        <Field label="Password" htmlFor="password" hint="At least 8 characters, with a letter and a digit." error={errors.password?.message}>
          <PasswordInput id="password" autoComplete="new-password" invalid={!!errors.password} {...register("password")} />
        </Field>
        <Field label="Confirm password" htmlFor="confirm" error={errors.confirm?.message}>
          <PasswordInput id="confirm" autoComplete="new-password" invalid={!!errors.confirm} {...register("confirm")} />
        </Field>
        {formError && <p role="alert" className="text-[12.5px] text-st-failed">{formError}</p>}
        <Button variant="primary" type="submit" className="w-full" loading={isSubmitting}>Create account</Button>
      </form>
    </AuthLayout>
  );
}
