import type { FieldProps } from "@rjsf/utils";
import { Fragment } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

type Service = {
  name: string;
  price_eur?: number | null;
  duration_min: number;
  client_presence_min: number;
};
type Services = Record<string, Service>;

type ErrorNode = {
  __errors?: string[];
  [key: string]: ErrorNode | string[] | undefined;
};

const MAX_SERVICES = 9;
const SERVICE_FIELDS = [
  "name",
  "price_eur",
  "duration_min",
  "client_presence_min",
] as const;
type ServiceFieldKey = (typeof SERVICE_FIELDS)[number];

function fieldErrors(
  node: ErrorNode | undefined,
  key: ServiceFieldKey,
): string[] {
  const child = node?.[key];
  if (!child || Array.isArray(child)) return [];
  return child.__errors ?? [];
}

function rowErrorMessages(node: ErrorNode | undefined): string[] {
  if (!node) return [];
  const messages: string[] = [...(node.__errors ?? [])];
  for (const field of SERVICE_FIELDS) {
    messages.push(...fieldErrors(node, field));
  }
  return messages;
}

function nextId(existing: string[]): string {
  const used = new Set(existing.map(Number).filter((n) => Number.isInteger(n)));
  let n = 1;
  while (used.has(n)) n++;
  return String(n);
}

export function ServicesField({
  schema,
  formData,
  onChange,
  disabled,
  readonly,
  errorSchema,
  fieldPathId,
}: FieldProps<Services>) {
  const services = formData ?? {};
  const locked = Boolean(disabled || readonly);
  const ids = Object.keys(services);
  const rootErrors = errorSchema as ErrorNode | undefined;
  const errors = rootErrors?.__errors;

  function update(id: string, current: Service, patch: Partial<Service>) {
    onChange({ ...services, [id]: { ...current, ...patch } }, fieldPathId.path);
  }
  function add() {
    onChange(
      {
        ...services,
        [nextId(ids)]: { name: "", duration_min: 30, client_presence_min: 30 },
      },
      fieldPathId.path,
    );
  }
  function remove(id: string) {
    const next = { ...services };
    delete next[id];
    onChange(next, fieldPathId.path);
  }

  return (
    <div className="space-y-3">
      {schema.title && <h3 className="font-medium">{schema.title}</h3>}
      {schema.description && (
        <p className="text-sm text-muted-foreground">{schema.description}</p>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Nombre</TableHead>
            <TableHead>Precio (€)</TableHead>
            <TableHead>Duración (min)</TableHead>
            <TableHead>Presencia del cliente (min)</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {Object.entries(services).map(([id, service]) => {
            const rawNode = rootErrors?.[id];
            const rowNode =
              rawNode && !Array.isArray(rawNode) ? rawNode : undefined;
            const rowLevelErrors = rowNode?.__errors ?? [];
            const rowMessages = rowErrorMessages(rowNode);
            const hasRowError = rowLevelErrors.length > 0;
            const errorId = `service-${id}-errors`;
            const nameInvalid =
              hasRowError || fieldErrors(rowNode, "name").length > 0;
            const priceInvalid =
              hasRowError || fieldErrors(rowNode, "price_eur").length > 0;
            const durationInvalid =
              hasRowError || fieldErrors(rowNode, "duration_min").length > 0;
            const presenceInvalid =
              hasRowError ||
              fieldErrors(rowNode, "client_presence_min").length > 0;
            // Caught here too, not only once the server rejects the save: the
            // duration is what's booked on the calendar, so it can never run past
            // how long the client stays (`packs.salon.config.Service.validate_presence`).
            const presenceTooShort =
              service.duration_min > service.client_presence_min;
            const presenceHintId = `service-${id}-presence-hint`;
            return (
              <Fragment key={id}>
                <TableRow>
                  <TableCell>
                    <Input
                      maxLength={24}
                      aria-label={`Nombre del servicio ${id}`}
                      aria-invalid={nameInvalid || undefined}
                      aria-describedby={nameInvalid ? errorId : undefined}
                      value={service.name}
                      disabled={locked}
                      onChange={(event) =>
                        update(id, service, { name: event.target.value })
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <Input
                      type="number"
                      min={0}
                      step="0.01"
                      aria-label={`Precio (€) del servicio ${id}`}
                      aria-invalid={priceInvalid || undefined}
                      aria-describedby={priceInvalid ? errorId : undefined}
                      disabled={locked}
                      value={service.price_eur ?? ""}
                      onChange={(event) =>
                        update(id, service, {
                          price_eur:
                            event.target.value === ""
                              ? null
                              : Number(event.target.value),
                        })
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <Input
                      type="number"
                      min={1}
                      aria-label={`Duración (min) del servicio ${id}`}
                      aria-invalid={durationInvalid || undefined}
                      aria-describedby={durationInvalid ? errorId : undefined}
                      disabled={locked}
                      value={service.duration_min}
                      onChange={(event) =>
                        update(id, service, {
                          duration_min: Number(event.target.value),
                        })
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <Input
                      type="number"
                      min={1}
                      aria-label={`Presencia del cliente (min) del servicio ${id}`}
                      aria-invalid={
                        presenceInvalid || presenceTooShort || undefined
                      }
                      aria-describedby={
                        presenceTooShort
                          ? presenceHintId
                          : presenceInvalid
                            ? errorId
                            : undefined
                      }
                      disabled={locked}
                      value={service.client_presence_min}
                      onChange={(event) =>
                        update(id, service, {
                          client_presence_min: Number(event.target.value),
                        })
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={locked}
                      onClick={() => remove(id)}
                    >
                      Eliminar
                    </Button>
                  </TableCell>
                </TableRow>
                {presenceTooShort && (
                  <TableRow>
                    <TableCell colSpan={5} className="pt-0">
                      <p
                        id={presenceHintId}
                        role="alert"
                        className="text-sm text-destructive"
                      >
                        La presencia del cliente no puede ser menor que la
                        duración.
                      </p>
                    </TableCell>
                  </TableRow>
                )}
                {rowMessages.length > 0 && (
                  <TableRow>
                    <TableCell colSpan={5} className="pt-0">
                      <ul
                        id={errorId}
                        role="alert"
                        className="text-sm text-destructive"
                      >
                        {rowMessages.map((error, index) => (
                          <li
                            // biome-ignore lint/suspicious/noArrayIndexKey: the same message can repeat
                            key={`${id}:${index}:${error}`}
                          >
                            {error}
                          </li>
                        ))}
                      </ul>
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            );
          })}
        </TableBody>
      </Table>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={locked || ids.length >= MAX_SERVICES}
        onClick={add}
      >
        Añadir servicio
      </Button>
      {errors && errors.length > 0 && (
        <ul role="alert" className="text-sm text-status-critical">
          {errors.map((error) => (
            <li key={error}>{error}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
