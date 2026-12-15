import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { LoginPage } from "@/features/auth/login-page";

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>): { redirect?: string } =>
    typeof search.redirect === "string" ? { redirect: search.redirect } : {},
  component: LoginRoute,
});

function LoginRoute() {
  const navigate = useNavigate();
  const { redirect } = Route.useSearch();

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background p-4">
      <h1 className="text-2xl font-semibold">Autobot</h1>
      <LoginPage onSuccess={() => navigate({ to: redirect || "/" })} />
    </div>
  );
}
