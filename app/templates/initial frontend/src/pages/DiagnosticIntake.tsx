import { useCallback, useEffect, useState } from "react";
import { ClipboardCheck, RefreshCw } from "lucide-react";
import { apiClient } from "@/api/client";
import { useTenantParams } from "@/context/TenantRoutingContext";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { getWorkspaceDashboardPath } from "@/lib/facility-workspace";
import { useNavigate } from "react-router-dom";

type RequestStatus = "RECEIVED" | "IN_REVIEW" | "ACCEPTED" | "DECLINED";
type DiagnosticRequest = {
  id: string;
  branch_id: string | null;
  branch_name: string | null;
  lab_test_id: string;
  service_name: string;
  full_name: string;
  email: string | null;
  phone: string | null;
  preferred_date: string | null;
  price_snapshot: number | null;
  currency_snapshot: string;
  status: RequestStatus;
  review_note: string | null;
  created_at: string;
  reviewed_at: string | null;
};
type DiagnosticRequestPage = { items: DiagnosticRequest[]; total: number; page: number; per_page: number; pages: number };

const statusOptions: Array<{ value: RequestStatus | "ALL"; label: string }> = [
  { value: "ALL", label: "All requests" },
  { value: "RECEIVED", label: "Received" },
  { value: "IN_REVIEW", label: "In review" },
  { value: "ACCEPTED", label: "Accepted" },
  { value: "DECLINED", label: "Declined" },
];

const money = (amount: number | null, currency: string) => amount == null
  ? "Confirm with patient"
  : new Intl.NumberFormat("en-NG", { style: "currency", currency }).format(amount);

const DiagnosticIntake = () => {
  const navigate = useNavigate();
  const { facilitySlug = "" } = useTenantParams();
  const [filter, setFilter] = useState<RequestStatus | "ALL">("RECEIVED");
  const [rows, setRows] = useState<DiagnosticRequest[]>([]);
  const [page, setPage] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const query = new URLSearchParams({ page: String(page), per_page: "25" });
      if (filter !== "ALL") query.set("status", filter);
      const response = await apiClient.get<DiagnosticRequestPage>(`/diagnostic-intake/requests?${query}`);
      setRows(response.items);
      setPageCount(response.pages);
      setTotal(response.total);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Diagnostic requests could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [filter, page]);

  useEffect(() => { void load(); }, [load]);

  const review = async (row: DiagnosticRequest, nextStatus: Exclude<RequestStatus, "RECEIVED">) => {
    setReviewing(row.id);
    setError("");
    try {
      await apiClient.post(`/diagnostic-intake/requests/${encodeURIComponent(row.id)}/review`, {
        status: nextStatus,
        review_note: reviewNotes[row.id]?.trim() || undefined,
      });
      setReviewNotes((current) => ({ ...current, [row.id]: "" }));
      await load();
    } catch (reviewError) {
      setError(reviewError instanceof Error ? reviewError.message : "Request review could not be saved.");
    } finally {
      setReviewing(null);
    }
  };

  return (
    <main className="min-h-screen bg-background">
      <header className="border-b border-border bg-card/80 px-6 py-5">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4">
          <div>
            <Button variant="ghost" className="mb-2 -ml-3" onClick={() => navigate(getWorkspaceDashboardPath(facilitySlug))}>Dashboard</Button>
            <h1 className="text-2xl font-bold">Diagnostic requests</h1>
            <p className="text-sm text-muted-foreground">Public enquiries awaiting staff confirmation. These are not patient records or lab orders.</p>
          </div>
          <Button variant="outline" onClick={() => void load()} disabled={loading} aria-label="Refresh requests"><RefreshCw className="mr-2 h-4 w-4" />Refresh</Button>
        </div>
      </header>
      <section className="mx-auto max-w-6xl space-y-4 p-6">
        <div className="flex max-w-xs items-center gap-3">
          <Label htmlFor="intake-status">Status</Label>
          <Select value={filter} onValueChange={(value) => { setPage(1); setFilter(value as RequestStatus | "ALL"); }}>
            <SelectTrigger id="intake-status"><SelectValue /></SelectTrigger>
            <SelectContent>{statusOptions.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        {error && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</p>}
        {loading ? <p className="py-12 text-center text-sm text-muted-foreground">Loading requests...</p> : rows.length === 0 ? (
          <Card><CardContent className="py-14 text-center text-sm text-muted-foreground">No requests match this status.</CardContent></Card>
        ) : rows.map((row) => (
          <Card key={row.id}>
            <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
              <div><CardTitle className="text-base">{row.service_name}</CardTitle><p className="mt-1 text-xs text-muted-foreground">{row.branch_name || "Facility"} · Received {new Date(row.created_at).toLocaleString()}</p></div>
              <span className="rounded-sm border px-2 py-1 text-xs font-medium">{row.status.replaceAll("_", " ")}</span>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
                <div><p className="text-xs text-muted-foreground">Requester</p><p className="font-medium">{row.full_name}</p></div>
                <div><p className="text-xs text-muted-foreground">Contact</p><p>{row.email || row.phone || "Not provided"}</p></div>
                <div><p className="text-xs text-muted-foreground">Preferred date</p><p>{row.preferred_date || "No preference"}</p></div>
                <div><p className="text-xs text-muted-foreground">Catalogue price at request</p><p>{money(row.price_snapshot, row.currency_snapshot)}</p></div>
              </div>
              {row.review_note && <p className="border-l-2 pl-3 text-sm text-muted-foreground">{row.review_note}</p>}
              {(row.status === "RECEIVED" || row.status === "IN_REVIEW") && (
                <div className="space-y-3 border-t pt-4">
                  <div className="space-y-2"><Label htmlFor={`review-note-${row.id}`}>Staff note{row.status === "RECEIVED" ? " (required to decline)" : ""}</Label><Input id={`review-note-${row.id}`} maxLength={1000} value={reviewNotes[row.id] || ""} onChange={(event) => setReviewNotes((current) => ({ ...current, [row.id]: event.target.value }))} /></div>
                  <div className="flex flex-wrap gap-2">
                    {row.status === "RECEIVED" && <Button variant="outline" disabled={reviewing === row.id} onClick={() => void review(row, "IN_REVIEW")}><ClipboardCheck className="mr-2 h-4 w-4" />Start review</Button>}
                    <Button disabled={reviewing === row.id} onClick={() => void review(row, "ACCEPTED")}>Accept request</Button>
                    <Button variant="destructive" disabled={reviewing === row.id || !(reviewNotes[row.id] || "").trim()} onClick={() => void review(row, "DECLINED")}>Decline</Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        ))}
        {!loading && pageCount > 1 && <div className="flex items-center justify-between border-t pt-4">
          <p className="text-sm text-muted-foreground">{total} request(s) · Page {page} of {pageCount}</p>
          <div className="flex gap-2"><Button variant="outline" disabled={page <= 1} onClick={() => setPage((value) => value - 1)}>Previous</Button><Button variant="outline" disabled={page >= pageCount} onClick={() => setPage((value) => value + 1)}>Next</Button></div>
        </div>}
      </section>
    </main>
  );
};

export default DiagnosticIntake;
