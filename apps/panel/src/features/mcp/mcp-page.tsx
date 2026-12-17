import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { TimeAgo } from "@/components/time-ago";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { errorDetail } from "@/lib/errors";
import { LIVE, qk } from "@/lib/queries";
import { useApiMutation } from "@/lib/use-api-mutation";
import { TokenDialog } from "./token-dialog";

type McpToken = components["schemas"]["McpTokenOut"];
type Ttl = components["schemas"]["McpTokenIn"]["ttl"];

const TTLS: { value: Ttl; label: string }[] = [
  { value: "12h", label: "12 horas" },
  { value: "7d", label: "7 días" },
  { value: "30d", label: "30 días" },
];

function status(token: McpToken) {
  if (token.revoked_at)
    return { label: "Revocado", variant: "destructive" as const };
  if (new Date(token.expires_at) <= new Date())
    return { label: "Caducado", variant: "outline" as const };
  return { label: "Vigente", variant: "default" as const };
}

function CreateTokenForm() {
  const [name, setName] = useState("");
  const [ttl, setTtl] = useState<Ttl>("12h");
  const client = useQueryClient();
  // El TOTP lo pide el cliente de la API al recibir `reauth_required`.
  const mutation = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/mcp-tokens", { body: { name: name.trim(), ttl } })),
    gcTime: 0, // la respuesta lleva el token: fuera de la memoria al cerrar
    onSuccess: () => {
      setName("");
      void client.invalidateQueries({ queryKey: qk.mcpTokens() });
    },
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    mutation.mutate();
  }
  return (
    <Card>
      <CardContent className="pt-6">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-4">
          <div className="grid gap-2">
            <Label htmlFor="mcp-name">Nombre</Label>
            <Input
              id="mcp-name"
              required
              maxLength={80}
              placeholder="p. ej. portátil"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="mcp-ttl">Caducidad</Label>
            <select
              id="mcp-ttl"
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              value={ttl}
              onChange={(event) => setTtl(event.target.value as Ttl)}
            >
              {TTLS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" disabled={!name.trim() || mutation.isPending}>
            Generar token
          </Button>
        </form>
        {mutation.isError && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            {errorDetail(mutation.error, "No se pudo generar el token.")}
          </p>
        )}
      </CardContent>
      <TokenDialog
        token={mutation.data?.token ?? null}
        onClose={() => mutation.reset()}
      />
    </Card>
  );
}

function RevokeAction({ token }: { token: McpToken }) {
  const [open, setOpen] = useState(false);
  const mutation = useApiMutation({
    fn: () =>
      unwrap(
        api.POST("/mcp-tokens/{token_id}/revoke", {
          params: { path: { token_id: token.id } },
        }),
      ),
    success: "Token revocado.",
    error: "No se pudo revocar el token.",
    invalidate: [qk.mcpTokens()],
  });
  return (
    <>
      <Button
        size="sm"
        variant="outline"
        disabled={mutation.isPending}
        onClick={() => setOpen(true)}
      >
        Revocar
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Revocar el token «${token.name}»`}
        description="Los clientes que lo usen dejarán de tener acceso al momento. No se puede deshacer."
        confirmLabel="Revocar"
        variant="destructive"
        onConfirm={() => mutation.mutate()}
      />
    </>
  );
}

function TokensTable({ tokens }: { tokens: McpToken[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {[
            "Nombre",
            "Creado por",
            "Creado",
            "Caduca",
            "Último uso",
            "Estado",
            "Acciones",
          ].map((label) => (
            <TableHead key={label}>{label}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {tokens.map((token) => {
          const state = status(token);
          return (
            <TableRow key={token.id}>
              <TableCell>{token.name}</TableCell>
              <TableCell>{token.username || "—"}</TableCell>
              <TableCell>
                <TimeAgo date={token.created_at} />
              </TableCell>
              <TableCell>
                <TimeAgo date={token.expires_at} />
              </TableCell>
              <TableCell>
                {token.last_used_at ? (
                  <TimeAgo date={token.last_used_at} />
                ) : (
                  "Nunca"
                )}
              </TableCell>
              <TableCell>
                <Badge variant={state.variant}>{state.label}</Badge>
              </TableCell>
              <TableCell>
                {state.label === "Vigente" && <RevokeAction token={token} />}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

export function McpPage() {
  const query = useQuery({
    queryKey: qk.mcpTokens(),
    ...LIVE,
    queryFn: () => unwrap(api.GET("/mcp-tokens")),
  });
  return (
    <div className="space-y-6">
      <PageHeader
        title="MCP"
        help="procedimientos/panel/#mcp"
        description="Tokens para que tu agente local consulte esta instalación, solo en lectura."
      />
      <CreateTokenForm />
      <QueryState
        query={query}
        loading="Cargando tokens…"
        error="No se pudieron cargar los tokens."
        isEmpty={(tokens) => tokens.length === 0}
        empty={<EmptyState message="No hay tokens todavía." />}
      >
        {(tokens) => <TokensTable tokens={tokens} />}
      </QueryState>
    </div>
  );
}
