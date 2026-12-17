// بند ٩٧: الشاشات كانت تبدأ دائمًا بـdata=null/loading=true فتُظهر هيكل
// التحميل ثم نفس البيانات فورًا، رغم أن الكاش المركزي عنده القيمة.
// useLoad بقى يقبل cachePath ويبدأ من peekApiCache عند وجوده.
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../api", () => ({
  apiGet: vi.fn(() => new Promise(() => {})),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
  peekApiCache: vi.fn(),
}));

import { peekApiCache } from "../api";
import { useLoad } from "../components/ui";

function Probe({ cachePath }: { cachePath?: string }) {
  const { data, loading } = useLoad<string[]>(() => Promise.resolve([]), [], cachePath);
  return <div>{loading ? "loading" : `data:${JSON.stringify(data)}`}</div>;
}

describe("٩٧ — useLoad يبدأ من الكاش", () => {
  it("يعرض البيانات فورًا بلا وميض تحميل لو الكاش فيه قيمة", () => {
    vi.mocked(peekApiCache).mockReturnValue(["a", "b"]);
    render(<Probe cachePath="/x/" />);
    expect(screen.getByText('data:["a","b"]')).toBeTruthy();
    expect(screen.queryByText("loading")).toBeNull();
  });

  it("بلا cachePath يبقى السلوك القديم: تحميل ثم بيانات", () => {
    vi.mocked(peekApiCache).mockReset();
    render(<Probe />);
    expect(screen.getByText("loading")).toBeTruthy();
    expect(peekApiCache).not.toHaveBeenCalled();
  });

  it("cachePath بلا قيمة في الكاش لا يعرض بيانات كاذبة", () => {
    vi.mocked(peekApiCache).mockReturnValue(undefined);
    render(<Probe cachePath="/y/" />);
    expect(screen.getByText("loading")).toBeTruthy();
  });
});
