import { lazy, Suspense } from "react";
import { Skeleton } from "@/components/ui/skeleton";

// Lazily loaded: CodeMirror is only needed on the SQL console, not on every
// other screen.
const CodeEditorInner = lazy(() => import("./code-editor-inner"));

export function CodeEditor(props: {
  value: string;
  onChange?: (value: string) => void;
  readOnly?: boolean;
  sqlSchema?: Record<string, string[]>;
  onRun?: () => void;
}) {
  return (
    <Suspense fallback={<Skeleton className="h-40 w-full" />}>
      <CodeEditorInner {...props} />
    </Suspense>
  );
}
