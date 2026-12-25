import { apiGet, type ModuleInfo } from "../api";
import { useLoad } from "../components/ui";

/** Optional data fetches should not request modules disabled for the company. */
export function useCompanyModule(companyId: number | null, code: string): boolean {
  const path = companyId ? `/modules/available/?company=${companyId}` : null;
  const state = useLoad(
    async () => ({ companyId, modules: path ? await apiGet<ModuleInfo[]>(path) : [] }),
    [path],
  );
  return state.data != null && state.data.companyId === companyId && state.data.modules.some((m) => m.code === code && m.is_active);
}
