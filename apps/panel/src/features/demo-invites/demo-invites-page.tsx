import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { RefreshWarning } from "@/components/refresh-warning";
import { TimeAgo } from "@/components/time-ago";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
import { downloadBlob } from "@/lib/download";
import { errorDetail } from "@/lib/errors";
import { LIVE_FIRST_PAGE, qk } from "@/lib/queries";
import { useApiMutation } from "@/lib/use-api-mutation";

type Invite = components["schemas"]["DemoInviteOut"];

const PAGE = 50;

function isActive(invite: Invite): boolean {
  if (invite.revoked_at) return false;
  if (invite.expires_at && new Date(invite.expires_at) <= new Date())
    return false;
  if (invite.uses >= invite.max_uses) return false;
  return true;
}

function status(invite: Invite): {
  label: string;
  variant: "default" | "secondary" | "destructive" | "outline";
} {
  if (invite.revoked_at) return { label: "Revocada", variant: "destructive" };
  if (invite.expires_at && new Date(invite.expires_at) <= new Date())
    return { label: "Caducada", variant: "outline" };
  if (invite.uses >= invite.max_uses)
    return { label: "Agotada", variant: "outline" };
  return { label: "Activa", variant: "default" };
}

function CreateInviteForm({
  onCreated,
}: {
  onCreated: (invite: Invite) => void;
}) {
  const [note, setNote] = useState("");
  const [maxUses, setMaxUses] = useState("1");
  const [expiresInDays, setExpiresInDays] = useState("7");
  const [neverExpires, setNeverExpires] = useState(false);
  const mutation = useApiMutation({
    fn: () =>
      unwrap(
        api.POST("/demo/invites", {
          body: {
            note,
            max_uses: Number(maxUses) || 1,
            expires_in_days: neverExpires ? null : Number(expiresInDays) || 1,
          },
        }),
      ),
    success: "Invitación creada.",
    invalidate: [qk.demoInvites()],
    onSuccess: (created) => {
      setNote("");
      onCreated(created);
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
            <Label htmlFor="invite-note">Nota (para quién es)</Label>
            <Input
              id="invite-note"
              maxLength={200}
              placeholder="p. ej. peluquero Juan"
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="invite-max-uses">Usos</Label>
            <Input
              id="invite-max-uses"
              type="number"
              min={1}
              max={1000}
              className="w-20"
              value={maxUses}
              onChange={(event) => setMaxUses(event.target.value)}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="invite-expires">Caduca en (días)</Label>
            <Input
              id="invite-expires"
              type="number"
              min={1}
              max={365}
              className="w-24"
              disabled={neverExpires}
              value={expiresInDays}
              onChange={(event) => setExpiresInDays(event.target.value)}
            />
          </div>
          <label className="flex items-center gap-2 pb-2 text-sm text-muted-foreground">
            <input
              type="checkbox"
              checked={neverExpires}
              onChange={(event) => setNeverExpires(event.target.checked)}
            />
            No caduca
          </label>
          <Button type="submit" disabled={mutation.isPending}>
            Crear invitación
          </Button>
        </form>
        {mutation.isError && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            {errorDetail(mutation.error, "No se pudo crear la invitación.")}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function RevokeAction({ invite }: { invite: Invite }) {
  const [open, setOpen] = useState(false);
  const mutation = useApiMutation({
    fn: () =>
      unwrap(
        api.POST("/demo/invites/{id}/revoke", {
          params: { path: { id: invite.id } },
        }),
      ),
    success: "Invitación revocada.",
    invalidate: [qk.demoInvites()],
    onSuccess: () => setOpen(false),
  });
  if (invite.revoked_at) return null;
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        Revocar
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Revocar invitación"
        description="Nadie podrá canjear este código a partir de ahora. Quien ya haya entrado con él conserva su acceso hasta que caduque."
        confirmLabel="Revocar"
        variant="destructive"
        onConfirm={() => mutation.mutate()}
      />
      {mutation.isError && (
        <p role="alert">{errorDetail(mutation.error, "No se pudo revocar.")}</p>
      )}
    </>
  );
}

function InviteQrDialog({
  invite,
  onOpenChange,
}: {
  invite: Invite | null;
  onOpenChange: (open: boolean) => void;
}) {
  // Drawn by the backend only when someone opens it, never for every row.
  const qr = useQuery({
    queryKey: qk.demoInviteQr(invite?.id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/demo/invites/{id}/qr", {
          params: { path: { id: invite?.id ?? "" } },
        }),
      ),
    enabled: Boolean(invite && invite.telegram_link !== null),
    staleTime: Number.POSITIVE_INFINITY,
  });

  function handleDownloadQr() {
    if (!invite || !qr.data?.qr_svg) return;
    downloadBlob(
      `demo-qr-${invite.code}.svg`,
      new Blob([qr.data.qr_svg], { type: "image/svg+xml;charset=utf-8" }),
    );
  }

  return (
    <Dialog open={invite !== null} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Código de invitación</DialogTitle>
          <DialogDescription>
            {invite?.note ||
              "Comparte el código o el enlace para dar acceso a la demo."}
          </DialogDescription>
        </DialogHeader>
        {invite && (
          <div className="space-y-4">
            <div className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-3 py-2">
              <span className="font-mono text-sm">{invite.code}</span>
              <CopyButton value={invite.code} label="Copiar código" />
            </div>
            {invite.telegram_link ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-3 py-2">
                  <span className="text-sm break-all">
                    {invite.telegram_link}
                  </span>
                  <CopyButton
                    value={invite.telegram_link}
                    label="Copiar enlace"
                  />
                </div>
                {qr.isError && (
                  <p role="alert" className="text-sm text-destructive">
                    {errorDetail(qr.error, "No se pudo generar el QR.")}
                  </p>
                )}
                {qr.isPending && (
                  <p className="text-sm text-muted-foreground">Generando QR…</p>
                )}
                {qr.data?.qr_svg && (
                  <div className="flex flex-col items-center gap-3">
                    <div className="h-44 w-44 rounded-lg border bg-white p-2 [&_svg]:h-full [&_svg]:w-full">
                      <div
                        className="h-full w-full"
                        // biome-ignore lint/security/noDangerouslySetInnerHtml: our own SVG, from the backend's QR generator (tools/ops/qr.py), never user-supplied markup.
                        dangerouslySetInnerHTML={{ __html: qr.data.qr_svg }}
                      />
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={handleDownloadQr}
                    >
                      <Download className="size-4" aria-hidden="true" />
                      Descargar QR
                    </Button>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                Configura DEMO_TELEGRAM_BOT_USERNAME para generar el enlace y el
                QR; de momento solo hay código.
              </p>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function DemoInvitesPage() {
  const [onlyActive, setOnlyActive] = useState(false);
  const [selectedInvite, setSelectedInvite] = useState<Invite | null>(null);
  const query = useInfiniteQuery({
    queryKey: qk.demoInvites(),
    ...LIVE_FIRST_PAGE,
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/demo/invites", {
          params: { query: { limit: PAGE, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const invites = query.data?.pages.flatMap((page) => page.items) ?? [];
  const visibleInvites = onlyActive ? invites.filter(isActive) : invites;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Invitaciones de demo"
        help="procedimientos/demo/"
        description="Acceso a la demo por código, sin tocar el .env del servidor."
      />
      <CreateInviteForm onCreated={(invite) => setSelectedInvite(invite)} />
      {query.isPending ? (
        <p>Cargando invitaciones…</p>
      ) : query.isError && !query.data ? (
        <ErrorState
          message={errorDetail(
            query.error,
            "No se pudieron cargar las invitaciones.",
          )}
          onRetry={() => void query.refetch()}
        />
      ) : invites.length === 0 ? (
        <EmptyState message="No hay invitaciones todavía." />
      ) : (
        <>
          {query.isError && (
            <RefreshWarning onRetry={() => void query.refetch()} />
          )}
          <div className="flex items-center justify-between gap-4">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={onlyActive}
                onChange={(event) => setOnlyActive(event.target.checked)}
              />
              Solo activas
            </label>
          </div>
          {visibleInvites.length === 0 ? (
            <EmptyState message="No hay invitaciones activas." />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  {[
                    "Nota",
                    "Usos",
                    "Caduca",
                    "Estado",
                    "Creada",
                    "Código",
                    "Acciones",
                  ].map((label) => (
                    <TableHead key={label}>{label}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {visibleInvites.map((invite) => {
                  const s = status(invite);
                  return (
                    <TableRow key={invite.id}>
                      <TableCell>{invite.note || "—"}</TableCell>
                      <TableCell>
                        {invite.uses}/{invite.max_uses}
                      </TableCell>
                      <TableCell>
                        {invite.expires_at ? (
                          <TimeAgo date={invite.expires_at} />
                        ) : (
                          "Nunca"
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={s.variant}>{s.label}</Badge>
                      </TableCell>
                      <TableCell>
                        <TimeAgo date={invite.created_at} />
                      </TableCell>
                      <TableCell>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setSelectedInvite(invite)}
                        >
                          Ver código
                        </Button>
                      </TableCell>
                      <TableCell>
                        <RevokeAction invite={invite} />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </>
      )}
      {query.hasNextPage && (
        <Button
          variant="outline"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          Cargar más
        </Button>
      )}
      <InviteQrDialog
        invite={selectedInvite}
        onOpenChange={(open) => !open && setSelectedInvite(null)}
      />
    </div>
  );
}
