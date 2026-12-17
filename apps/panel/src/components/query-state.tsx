import type { ReactNode } from "react";
import { ErrorState } from "@/components/error-state";
import { RefreshWarning } from "@/components/refresh-warning";
import { errorMessage } from "@/lib/errors";

export interface QueryLike<T> {
  data: T | undefined;
  error: unknown;
  isPending: boolean;
  isError: boolean;
  refetch: () => Promise<unknown>;
}

/** Loading, error and empty states of a query. A failed background refetch keeps the last
 * data on screen, and `children` at the same place in the tree, so an editor inside never
 * loses unsaved input: the full error is only for having nothing to show. */
export function QueryState<T>({
  query,
  loading,
  loadingFallback,
  error,
  exactError,
  loadingClassName,
  isEmpty,
  empty,
  children,
}: {
  query: QueryLike<T>;
  loading: string;
  loadingFallback?: ReactNode;
  error: string;
  exactError?: boolean;
  loadingClassName?: string;
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending) {
    return loadingFallback ?? <p className={loadingClassName}>{loading}</p>;
  }
  if (!query.data) {
    return (
      <ErrorState
        message={exactError ? error : errorMessage(query.error, error)}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (isEmpty?.(query.data)) {
    return (
      <>
        {query.isError && (
          <RefreshWarning onRetry={() => void query.refetch()} />
        )}
        {empty}
      </>
    );
  }
  return (
    <>
      {query.isError && <RefreshWarning onRetry={() => void query.refetch()} />}
      {children(query.data)}
    </>
  );
}
