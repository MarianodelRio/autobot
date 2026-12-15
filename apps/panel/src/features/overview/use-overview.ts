import { useQuery } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import { LIVE, qk } from "@/lib/queries";

export function useOverview() {
  return useQuery({
    queryKey: qk.overview(),
    queryFn: () => unwrap(api.GET("/overview")),
    ...LIVE,
  });
}
