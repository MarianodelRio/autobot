import { Link } from "@tanstack/react-router";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";

/** What a path that matches no route shows (the router's own default is an English
 * «Not Found»). */
export function NotFound() {
  return (
    <div className="p-6">
      <EmptyState
        message="Página no encontrada."
        action={
          <Button asChild variant="outline" size="sm">
            <Link to="/">Ir al inicio</Link>
          </Button>
        }
      />
    </div>
  );
}
