import Form from "@rjsf/shadcn";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ComponentProps,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { type ApiError, api, unwrap } from "@/api/client";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { errorsToSchema } from "@/features/tenants/config/editor";
import { TimezoneSelect } from "@/features/tenants/config/timezone-widget";
import { validator } from "@/lib/form-validator";
import {
  invalidateKeys,
  packSchemaQueryOptions,
  packsQueryOptions,
  qk,
} from "@/lib/queries";
import { slugFromName, validSlug } from "./slug";

type ChannelType = "whatsapp" | "telegram";
type FieldErrors = Record<string, string[]>;
type ExtraErrors = NonNullable<ComponentProps<typeof Form>["extraErrors"]>;

const KNOWN_FIELDS = new Set([
  "pack",
  "name",
  "slug",
  "timezone",
  "channel_type",
  "datasets",
]);

function blankFieldsSchema(
  document: Record<string, unknown>,
  nullKeys: string[],
): Record<string, unknown> | null {
  if (nullKeys.length === 0) return null;
  const docProps = document.properties as Record<string, unknown> | undefined;
  const configNode = docProps?.config as Record<string, unknown> | undefined;
  const configProps = configNode?.properties as
    | Record<string, unknown>
    | undefined;
  if (!configProps) return null;
  const properties: Record<string, unknown> = {};
  for (const key of nullKeys) {
    if (key in configProps) properties[key] = configProps[key];
  }
  const keys = Object.keys(properties);
  if (keys.length === 0) return null;
  const required = Array.isArray(configNode?.required)
    ? configNode.required
    : [];
  return {
    type: "object",
    $defs: document.$defs,
    required: keys.filter((key) => required.includes(key)),
    properties,
  };
}

function blankFieldsUi(
  value: Record<string, unknown>,
  nullKeys: Set<string>,
): ComponentProps<typeof Form>["uiSchema"] {
  const result: Record<string, Record<string, unknown>> = {};
  const widgets = value.widgets;
  if (widgets && typeof widgets === "object") {
    for (const [path, widget] of Object.entries(widgets)) {
      if (!path.startsWith("config.")) continue;
      const key = path.slice(7);
      if (!nullKeys.has(key.split(".")[0] ?? "")) continue;
      result[key] = { ...result[key], "ui:widget": widget };
    }
  }
  return result;
}

function splitServerErrors(
  details: string[],
  nullKeys: Set<string>,
): {
  fields: FieldErrors;
  configErrors: ExtraErrors;
  general: string[];
} {
  const fields: FieldErrors = {};
  const configDetails: string[] = [];
  const general: string[] = [];
  for (const detail of details) {
    const colon = detail.indexOf(":");
    if (colon < 0) {
      general.push(detail);
      continue;
    }
    const rawPath = detail
      .slice(0, colon)
      .trim()
      .replace(/^(body\.)?(payload\.)?/, "");
    const message = detail.slice(colon + 1).trim();
    const top = rawPath.split(".")[0] ?? "";
    if (rawPath.startsWith("config.")) {
      const configKey = rawPath.slice(7).split(".")[0] ?? "";
      if (nullKeys.has(configKey)) {
        configDetails.push(`${rawPath.slice(7)}: ${message}`);
      } else {
        general.push(detail);
      }
    } else if (rawPath.startsWith("datasets.") || KNOWN_FIELDS.has(top)) {
      const key = rawPath.startsWith("datasets.") ? rawPath : top;
      fields[key] = [...(fields[key] ?? []), message];
    } else {
      general.push(detail);
    }
  }
  return {
    fields,
    configErrors: errorsToSchema(configDetails),
    general,
  };
}

function FieldAlerts({ errors }: { errors?: string[] }) {
  if (!errors?.length) return null;
  return (
    <>
      {errors.map((error, index) => (
        <p
          // biome-ignore lint/suspicious/noArrayIndexKey: the same message can repeat
          key={`${index}:${error}`}
          role="alert"
          className="text-sm text-destructive"
        >
          {error}
        </p>
      ))}
    </>
  );
}

function DatasetChoiceField({
  pack,
  dataset,
  value,
  errors,
  onChange,
}: {
  pack: string;
  dataset: string;
  value: string;
  errors?: string[];
  onChange: (name: string) => void;
}) {
  const entries = useQuery({
    queryKey: qk.datasetLibrary(pack, dataset),
    queryFn: () =>
      unwrap(
        api.GET("/packs/{pack}/datasets/{dataset}/library", {
          params: { path: { pack, dataset } },
        }),
      ),
  });
  if (entries.isPending) return <p>Cargando biblioteca de {dataset}…</p>;
  if (entries.isError)
    return (
      <ErrorState
        message={`No se pudo cargar la biblioteca de ${dataset}.`}
        onRetry={() => void entries.refetch()}
      />
    );
  if (entries.data.length === 0)
    return (
      <p role="alert" className="text-sm text-destructive">
        No hay ninguna entrada subida para «{dataset}». Súbela primero con{" "}
        <code>make bus-subir</code>.
      </p>
    );
  return (
    <fieldset className="space-y-2 rounded-md border p-3">
      <legend className="px-1 font-medium">{dataset}</legend>
      {entries.data.map((entry) => {
        const towns = entry.summary.pueblos;
        return (
          <label key={entry.name} className="flex items-start gap-2 text-sm">
            <input
              type="radio"
              name={`dataset-${dataset}`}
              checked={value === entry.name}
              onChange={() => onChange(entry.name)}
            />
            <span>
              <strong>{entry.name}</strong> (v{entry.version})
              {Array.isArray(towns) && (
                <span className="text-muted-foreground">
                  {" "}
                  · {towns.join(", ")}
                </span>
              )}
            </span>
          </label>
        );
      })}
      <FieldAlerts errors={errors} />
    </fieldset>
  );
}

export function OnboardingPage({
  onCreated,
}: {
  onCreated: (slug: string) => void;
}) {
  const client = useQueryClient();
  const packs = useQuery(packsQueryOptions());
  const [pack, setPack] = useState("");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [debouncedSlug, setDebouncedSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [channel, setChannel] = useState<ChannelType>("whatsapp");
  const [timezone, setTimezone] = useState("Europe/Madrid");
  const [blankValues, setBlankValues] = useState<Record<string, unknown>>({});
  const [datasetChoices, setDatasetChoices] = useState<Record<string, string>>(
    {},
  );
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [validationErrors, setValidationErrors] = useState<ExtraErrors>({});
  const [generalErrors, setGeneralErrors] = useState<string[]>([]);
  const [pending, setPending] = useState(false);
  const creating = useRef(false);

  useEffect(() => {
    const first = packs.data?.[0]?.name;
    if (!pack && first) setPack(first);
  }, [pack, packs.data]);

  const schema = useQuery({
    ...packSchemaQueryOptions(pack),
    enabled: !!pack,
  });

  const template = useQuery({
    queryKey: qk.packTemplate(pack),
    queryFn: () =>
      unwrap(
        api.GET("/packs/{pack}/template", {
          params: { path: { pack } },
        }),
      ),
    enabled: !!pack,
  });

  const templateConfig = template.data?.config ?? null;
  // The pack's own `blank_fields` (never every field the template happens to hold
  // `null`, such as `manual_confirmations_since`, which is `null` by default but
  // governed by its own checkbox, not part of the alta).
  const nullKeys = useMemo(
    () => template.data?.blank_fields ?? [],
    [template.data],
  );
  const nullKeySet = useMemo(() => new Set(nullKeys), [nullKeys]);

  const blankSchema = useMemo(
    () =>
      schema.data ? blankFieldsSchema(schema.data.document, nullKeys) : null,
    [schema.data, nullKeys],
  );
  const blankUi = useMemo(
    () => (schema.data ? blankFieldsUi(schema.data.ui_schema, nullKeySet) : {}),
    [schema.data, nullKeySet],
  );

  const selectedPack = packs.data?.find((p) => p.name === pack);
  const datasetNames = selectedPack?.dataset_names ?? [];
  const needsDatasets = datasetNames.length > 0;
  const datasetsChosen = datasetNames.every((d) => datasetChoices[d]);

  useEffect(() => {
    if (!validSlug(slug)) {
      setDebouncedSlug("");
      return;
    }
    const timer = window.setTimeout(() => setDebouncedSlug(slug), 300);
    return () => window.clearTimeout(timer);
  }, [slug]);

  const slugPendingDebounce = validSlug(slug) && debouncedSlug !== slug;
  const available = useQuery({
    queryKey: qk.slugAvailability(debouncedSlug),
    queryFn: () =>
      unwrap(
        api.GET("/tenant-slug-availability", {
          params: { query: { slug: debouncedSlug } },
        }),
      ),
    enabled: validSlug(debouncedSlug),
    staleTime: 0,
    retry: false,
  });

  function clearFieldError(field: string) {
    if (!(field in fieldErrors)) return;
    setFieldErrors((prev) => {
      const next = { ...prev };
      delete next[field];
      return next;
    });
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (creating.current || !templateConfig) return;
    setFieldErrors({});
    setValidationErrors({});
    setGeneralErrors([]);

    if (blankSchema) {
      const result = validator.validateFormData(blankValues, blankSchema);
      if (result.errors.length > 0) {
        setValidationErrors(result.errorSchema);
        return;
      }
    }

    creating.current = true;
    setPending(true);
    try {
      await unwrap(
        api.POST("/tenants", {
          body: {
            pack,
            slug,
            name: name.trim(),
            timezone: timezone.trim(),
            channel_type: channel,
            // A blank field left empty is omitted, so the pack's default applies.
            config: Object.fromEntries(
              Object.entries({ ...templateConfig, ...blankValues }).filter(
                ([, value]) => value !== null && value !== undefined,
              ),
            ),
            comment: "",
            dataset_choices: needsDatasets ? datasetChoices : undefined,
          },
        }),
      );
      invalidateKeys(client, [qk.tenants(), qk.overview()]);
      onCreated(slug);
    } catch (error) {
      const e = error as ApiError;
      if (e.status === 409) {
        setFieldErrors({ slug: [e.message || "El slug ya existe."] });
        invalidateKeys(client, [qk.slugAvailability(slug)]);
      } else if (e.status === 422 || e.status === 400) {
        const details = e.details ?? [];
        if (details.length > 0) {
          const parsed = splitServerErrors(details, nullKeySet);
          setFieldErrors(parsed.fields);
          setValidationErrors(parsed.configErrors);
          setGeneralErrors(parsed.general);
        } else {
          setGeneralErrors([e.message || "No se pudo crear el cliente."]);
        }
      } else {
        setGeneralErrors([e.message || "No se pudo crear el cliente."]);
      }
    } finally {
      creating.current = false;
      setPending(false);
    }
  }

  const packDataLoading = schema.isPending || template.isPending;
  const packDataError = schema.isError || template.isError;
  const slugChecking = slugPendingDebounce || available.isFetching;
  const canSubmit =
    !pending &&
    !!pack &&
    !!name.trim() &&
    !!timezone.trim() &&
    validSlug(slug) &&
    !slugChecking &&
    !!available.data?.available &&
    !available.isError &&
    !packDataLoading &&
    !packDataError &&
    templateConfig !== null &&
    datasetsChosen;

  const missingRequirements: string[] = [];
  if (!pending && !packDataLoading && !packDataError) {
    if (!pack) missingRequirements.push("Selecciona un pack");
    if (!name.trim()) missingRequirements.push("Indica el nombre del negocio");
    if (!slug) missingRequirements.push("Indica un slug");
    else if (!validSlug(slug))
      missingRequirements.push("Corrige el formato del slug");
    else if (slugChecking)
      missingRequirements.push("Espera a que se compruebe el slug");
    else if (available.isError)
      missingRequirements.push("Comprueba la disponibilidad del slug");
    else if (available.data && !available.data.available)
      missingRequirements.push("Elige un slug que no esté en uso");
    if (!timezone.trim()) missingRequirements.push("Indica la zona horaria");
    const missingDatasets = datasetNames.filter((d) => !datasetChoices[d]);
    if (missingDatasets.length > 0) {
      missingRequirements.push(`Selecciona ${missingDatasets.join(", ")}`);
    }
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Nuevo cliente"
        help="procedimientos/alta-baja-negocio/"
      />
      {packs.isPending ? (
        <p>Cargando packs…</p>
      ) : packs.isError ? (
        <ErrorState
          message="No se pudieron cargar los packs."
          onRetry={() => void packs.refetch()}
        />
      ) : packs.data.length === 0 ? (
        <p>No hay packs disponibles.</p>
      ) : (
        // Sin la validación nativa: bloquearía el envío con el aviso genérico del
        // navegador antes de que salga el mensaje de cada campo.
        <form
          noValidate
          onSubmit={(e) => void handleSubmit(e)}
          className="max-w-lg space-y-4"
        >
          <div className="space-y-1">
            <Label htmlFor="new-pack">Pack</Label>
            <select
              id="new-pack"
              className="block w-full rounded-md border bg-background p-2"
              value={pack}
              onChange={(event) => {
                setPack(event.target.value);
                setBlankValues({});
                setDatasetChoices({});
                setFieldErrors({});
                setValidationErrors({});
                setGeneralErrors([]);
              }}
            >
              {packs.data.map((item) => (
                <option key={item.name} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
            <FieldAlerts errors={fieldErrors.pack} />
          </div>

          <div className="space-y-1">
            <Label htmlFor="new-name">Nombre</Label>
            <Input
              id="new-name"
              value={name}
              onChange={(event) => {
                const value = event.target.value;
                setName(value);
                if (!slugEdited) setSlug(slugFromName(value));
                clearFieldError("name");
              }}
            />
            <FieldAlerts errors={fieldErrors.name} />
          </div>

          <div className="space-y-1">
            <Label htmlFor="new-slug">Slug</Label>
            <Input
              id="new-slug"
              value={slug}
              onChange={(event) => {
                setSlug(event.target.value);
                setSlugEdited(true);
                clearFieldError("slug");
              }}
            />
            {slug && !validSlug(slug) && (
              <p role="alert" className="text-sm text-destructive">
                Usa hasta 64 letras minúsculas, números y guiones.
              </p>
            )}
            {validSlug(slug) &&
              (slugChecking ? (
                <p className="text-sm text-muted-foreground">
                  Comprobando disponibilidad…
                </p>
              ) : available.isError ? (
                <p role="alert" className="text-sm text-destructive">
                  No se pudo comprobar el slug.
                </p>
              ) : (
                available.data && (
                  <p
                    className={
                      available.data.available
                        ? "text-sm text-muted-foreground"
                        : "text-sm text-destructive"
                    }
                  >
                    {available.data.available
                      ? "Slug disponible."
                      : "Este slug ya existe."}
                  </p>
                )
              ))}
            <FieldAlerts errors={fieldErrors.slug} />
          </div>

          <div className="space-y-1">
            <Label htmlFor="new-channel">Canal</Label>
            <select
              id="new-channel"
              className="block w-full rounded-md border bg-background p-2"
              value={channel}
              onChange={(event) => {
                setChannel(event.target.value as ChannelType);
                clearFieldError("channel_type");
              }}
            >
              <option value="whatsapp">WhatsApp</option>
              <option value="telegram">Telegram</option>
            </select>
            <FieldAlerts errors={fieldErrors.channel_type} />
          </div>

          <div className="space-y-1">
            <Label htmlFor="new-timezone">Zona horaria</Label>
            <TimezoneSelect
              id="new-timezone"
              value={timezone}
              onChange={(tz) => {
                setTimezone(tz);
                clearFieldError("timezone");
              }}
            />
            <FieldAlerts errors={fieldErrors.timezone} />
          </div>

          {packDataLoading ? (
            <p className="text-sm text-muted-foreground">
              Cargando plantilla del pack…
            </p>
          ) : packDataError ? (
            <ErrorState
              message="No se pudo cargar la plantilla del pack."
              onRetry={() => {
                void schema.refetch();
                void template.refetch();
              }}
            />
          ) : (
            blankSchema && (
              <Form
                tagName="div"
                schema={blankSchema}
                uiSchema={blankUi}
                validator={validator}
                formData={blankValues}
                extraErrors={validationErrors}
                showErrorList={false}
                onChange={({ formData }) => {
                  if (formData && typeof formData === "object")
                    setBlankValues(formData as Record<string, unknown>);
                  setValidationErrors({});
                }}
              >
                <div />
              </Form>
            )
          )}

          {needsDatasets && (
            <div className="space-y-3">
              {datasetNames.map((dataset) => (
                <DatasetChoiceField
                  key={dataset}
                  pack={pack}
                  dataset={dataset}
                  value={datasetChoices[dataset] ?? ""}
                  errors={fieldErrors[`datasets.${dataset}`]}
                  onChange={(entryName) => {
                    setDatasetChoices((prev) => ({
                      ...prev,
                      [dataset]: entryName,
                    }));
                    clearFieldError(`datasets.${dataset}`);
                    clearFieldError("datasets");
                  }}
                />
              ))}
              <FieldAlerts errors={fieldErrors.datasets} />
            </div>
          )}

          {generalErrors.length > 0 && (
            <ul role="alert" className="text-sm text-destructive">
              {generalErrors.map((error, index) => (
                <li
                  // biome-ignore lint/suspicious/noArrayIndexKey: the same message can repeat
                  key={`${index}:${error}`}
                >
                  {error}
                </li>
              ))}
            </ul>
          )}

          <div className="space-y-2">
            <Button
              type="submit"
              disabled={!canSubmit}
              aria-describedby={
                !canSubmit && missingRequirements.length > 0
                  ? "onboarding-missing-requirements"
                  : undefined
              }
            >
              Crear cliente
            </Button>
            {!canSubmit && missingRequirements.length > 0 && (
              <div
                id="onboarding-missing-requirements"
                className="text-sm text-muted-foreground"
              >
                <p>Pendiente para crear el cliente:</p>
                <ul className="list-disc pl-5">
                  {missingRequirements.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </form>
      )}
    </div>
  );
}
