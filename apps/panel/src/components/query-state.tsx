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

export function QueryState<T>({
  query,
  loading,
  error,
  exactError,
  loadingClassName,
  isEmpty,
  empty,
  children,
}: {
  query: QueryLike<T>;
  loading: string;
  error: string;
  exactError?: boolean;
  loadingClassName?: string;
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending) {
    return <p className={loadingClassName}>{loading}</p>;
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
