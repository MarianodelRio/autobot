import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff } from "lucide-react";
import { type FormEvent, useState } from "react";
import type { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { type LoginPayload, login } from "./api";
import { meQueryOptions } from "./use-me";

type Field = keyof LoginPayload;
type FieldErrors = Partial<Record<Field, string>>;

const GENERIC_ERROR = "No se ha podido iniciar sesión.";

function validate(values: LoginPayload): FieldErrors {
  const next: FieldErrors = {};
  if (!values.username) next.username = "Falta el usuario.";
  if (!values.password) next.password = "Falta la contraseña.";
  if (!/^\d{6}$/.test(values.otp)) next.otp = "El código tiene 6 dígitos.";
  return next;
}

export function LoginPage({ onSuccess }: { onSuccess: () => void }) {
  const queryClient = useQueryClient();
  const [errors, setErrors] = useState<FieldErrors>({});
  const [showPassword, setShowPassword] = useState(false);

  const mutation = useMutation<
    Awaited<ReturnType<typeof login>>,
    ApiError,
    LoginPayload
  >({
    mutationFn: login,
    onSuccess: (me) => {
      queryClient.setQueryData(meQueryOptions.queryKey, me);
      onSuccess();
    },
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const values: LoginPayload = {
      username: String(data.get("username") ?? ""),
      password: String(data.get("password") ?? ""),
      otp: String(data.get("otp") ?? ""),
    };
    const next = validate(values);
    setErrors(next);
    const first = (["username", "password", "otp"] as const).find(
      (k) => next[k],
    );
    if (first) {
      form.querySelector<HTMLInputElement>(`[name="${first}"]`)?.focus();
      return;
    }
    mutation.mutate(values);
  }

  return (
    <form
      className="mx-auto flex w-full max-w-sm flex-col gap-4"
      onSubmit={handleSubmit}
    >
      <div className="grid gap-2">
        <Label htmlFor="username">Usuario</Label>
        <Input id="username" name="username" autoComplete="username" />
        {errors.username && (
          <p className="text-sm text-destructive">{errors.username}</p>
        )}
      </div>
      <div className="grid gap-2">
        <Label htmlFor="password">Contraseña</Label>
        <div className="relative">
          <Input
            id="password"
            name="password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            className="pr-10"
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label={
              showPassword ? "Ocultar contraseña" : "Mostrar contraseña"
            }
            aria-pressed={showPassword}
            onClick={() => setShowPassword((prev) => !prev)}
            className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground hover:text-foreground"
          >
            {showPassword ? (
              <EyeOff aria-hidden="true" />
            ) : (
              <Eye aria-hidden="true" />
            )}
          </Button>
        </div>
        {errors.password && (
          <p className="text-sm text-destructive">{errors.password}</p>
        )}
      </div>
      <div className="grid gap-2">
        <Label htmlFor="otp">Código</Label>
        <Input
          id="otp"
          name="otp"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
        />
        {errors.otp && <p className="text-sm text-destructive">{errors.otp}</p>}
      </div>
      {mutation.error && (
        <p role="alert" className="text-sm text-destructive">
          {mutation.error.message || GENERIC_ERROR}
        </p>
      )}
      <Button type="submit" loading={mutation.isPending}>
        Entrar
      </Button>
    </form>
  );
}
