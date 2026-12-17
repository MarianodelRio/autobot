import { sql } from "@codemirror/lang-sql";
import CodeMirror from "@uiw/react-codemirror";
import { useTheme } from "@/lib/theme";

export default function CodeEditorInner({
  value,
  onChange,
  readOnly,
  sqlSchema,
  onRun,
}: {
  value: string;
  onChange?: (value: string) => void;
  readOnly?: boolean;
  /** Table -> column names, for SQL autocompletion against the data catalogue. */
  sqlSchema?: Record<string, string[]>;
  /** Called on ⌘Enter / Ctrl+Enter, e.g. to run the query. */
  onRun?: () => void;
}) {
  const { theme } = useTheme();

  return (
    <CodeMirror
      className="overflow-hidden rounded-md border border-input"
      value={value}
      onChange={onChange}
      extensions={[sql({ schema: sqlSchema })]}
      theme={theme}
      readOnly={readOnly}
      onKeyDown={(event) => {
        if (
          onRun &&
          (event.metaKey || event.ctrlKey) &&
          event.key === "Enter"
        ) {
          event.preventDefault();
          onRun();
        }
      }}
    />
  );
}
