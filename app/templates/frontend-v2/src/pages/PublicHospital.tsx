import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useTenantParams } from "@/context/TenantRoutingContext";
import { Building2, Clock, Globe, Phone, TestTube2 } from "lucide-react";
import { apiClient } from "@/api/client";
import { createIdempotencyKey } from "@/lib/idempotency";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type PublicService = {
  id?: string | null;
  name: string;
  price?: number | null;
  duration?: string | null;
  description?: string | null;
};

type PublicDepartment = {
  id: string;
  name: string;
  location?: string;
  is_visible: boolean;
  services: PublicService[];
};

type PublicProfileData = {
  display_name: string;
  description: string;
  phone: string;
  email: string;
  public_branches: Array<{ id: string; name: string; location: string }>;
  departments: PublicDepartment[];
  diagnostic_services: Array<{
    id: string;
    name: string;
    code: string;
    description?: string | null;
    category?: string | null;
    price?: number | null;
    currency: string;
    preparation_instructions?: string | null;
    turnaround_hours?: number | null;
  }>;
};

const PublicHospital = () => {
  const { facilitySlug = "" } = useTenantParams();
  const [profile, setProfile] = useState<PublicProfileData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [requestService, setRequestService] = useState<PublicProfileData["diagnostic_services"][number] | null>(null);
  const [requestName, setRequestName] = useState("");
  const [requestEmail, setRequestEmail] = useState("");
  const [requestPhone, setRequestPhone] = useState("");
  const [requestDate, setRequestDate] = useState("");
  const [requestBranch, setRequestBranch] = useState("");
  const [requestConsent, setRequestConsent] = useState(false);
  const [requestPending, setRequestPending] = useState(false);
  const [requestError, setRequestError] = useState("");
  const [requestMessage, setRequestMessage] = useState("");
  const submitLock = useRef(false);
  const requestKey = useRef("");

  useEffect(() => {
    if (!facilitySlug) return;
    apiClient
      .get<PublicProfileData>(`/public/facilities/${facilitySlug}`)
      .then((data) => {
        setProfile(data);
        setError("");
      })
      .catch((loadError) => {
        setError(loadError instanceof Error ? loadError.message : "Public profile could not be loaded.");
      })
      .finally(() => setLoading(false));
  }, [facilitySlug]);

  const visibleDepartments = useMemo(
    () => (profile?.departments || []).filter((department) => department.is_visible),
    [profile?.departments]
  );

  const submitDiagnosticRequest = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!requestService || submitLock.current) return;
    submitLock.current = true;
    setRequestPending(true);
    setRequestError("");
    setRequestMessage("");
    try {
      requestKey.current ||= createIdempotencyKey("public-diagnostic-request");
      const response = await apiClient.request<{ message: string }>(
        `/public/facilities/${encodeURIComponent(facilitySlug)}/diagnostic-requests`,
        { method: "POST", headers: { "Idempotency-Key": requestKey.current }, body: {
          lab_test_id: requestService.id,
          branch_id: requestBranch || (profile?.public_branches.length === 1 ? profile.public_branches[0].id : undefined),
          full_name: requestName.trim(),
          email: requestEmail.trim() || undefined,
          phone: requestPhone.trim() || undefined,
          preferred_date: requestDate || undefined,
          consent: requestConsent,
        } }
      );
      setRequestMessage(response.message);
      requestKey.current = "";
    } catch (submitError) {
      setRequestError(submitError instanceof Error ? submitError.message : "Your request could not be submitted.");
    } finally {
      submitLock.current = false;
      setRequestPending(false);
    }
  };

  if (loading) {
    return <div className="flex min-h-screen items-center justify-center bg-background text-muted-foreground">Loading hospital profile...</div>;
  }

  if (error || !profile) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <Card className="max-w-md border-border/60">
          <CardContent className="p-6 text-center">
            <p className="font-semibold text-foreground">Profile unavailable</p>
            <p className="mt-2 text-sm text-muted-foreground">{error || "This hospital profile is not available yet."}</p>
            <Button asChild variant="outline" className="mt-5"><Link to="/">Back home</Link></Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b border-border bg-card/80 px-6 py-4 backdrop-blur-lg">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4">
          <span className="text-sm font-medium text-muted-foreground">HIS.Pro care directory</span>
          <Badge variant="default">Public</Badge>
        </div>
      </header>
      <main className="mx-auto max-w-6xl space-y-6 p-6">
        <section className="rounded-2xl border border-border/60 bg-card p-6">
          <div className="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <div className="mb-3 flex items-center gap-2 text-sm text-primary"><Globe className="h-4 w-4" /> HIS.Pro Hospital Profile</div>
              <h1 className="text-3xl font-extrabold tracking-tight text-foreground">{profile.display_name}</h1>
              <p className="mt-3 max-w-3xl text-muted-foreground">{profile.description || "Care services and clinic information will appear here."}</p>
            </div>
            <div className="space-y-2 text-sm text-muted-foreground">
              {profile.phone && <p className="flex items-center gap-2"><Phone className="h-4 w-4" /> {profile.phone}</p>}
              {profile.email && <p>{profile.email}</p>}
            </div>
          </div>
        </section>

        <section className="grid gap-4 md:grid-cols-2">
          {visibleDepartments.length === 0 ? (
            <Card className="border-border/60 md:col-span-2"><CardContent className="p-8 text-center text-sm text-muted-foreground">No public departments are visible yet.</CardContent></Card>
          ) : visibleDepartments.map((department) => (
            <Card key={department.id} className="border-border/60">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base"><Building2 className="h-4 w-4 text-primary" /> {department.name}</CardTitle>
                {department.location && <p className="text-sm text-muted-foreground">{department.location}</p>}
              </CardHeader>
              <CardContent className="space-y-3">
                {(department.services || []).length === 0 ? <p className="text-sm text-muted-foreground">No services listed yet.</p> : department.services.map((service, index) => (
                  <div key={`${service.name}-${index}`} className="flex items-center justify-between gap-3 rounded-lg border border-border/60 p-3">
                    <div>
                      <p className="text-sm font-semibold text-foreground">{service.name}</p>
                      {service.duration && <p className="flex items-center gap-1 text-xs text-muted-foreground"><Clock className="h-3 w-3" /> {service.duration}</p>}
                    </div>
                    <p className="text-sm font-semibold text-foreground">{service.price ? `₦${service.price.toLocaleString()}` : "Ask clinic"}</p>
                  </div>
                ))}
              </CardContent>
            </Card>
          ))}
        </section>

        {profile.diagnostic_services.length > 0 && (
          <section className="space-y-3">
            <h2 className="flex items-center gap-2 text-xl font-bold"><TestTube2 className="h-5 w-5 text-primary" /> Diagnostic Services</h2>
            <div className="grid gap-3 md:grid-cols-2">
              {profile.diagnostic_services.map((service) => (
                <Card key={service.id} className="border-border/60">
                  <CardContent className="space-y-2 p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div><p className="font-semibold">{service.name}</p><p className="text-xs text-muted-foreground">{service.category || "Laboratory"} · {service.code}</p></div>
                      <p className="shrink-0 text-sm font-semibold">{service.price == null ? "Ask clinic" : new Intl.NumberFormat("en-NG", { style: "currency", currency: service.currency }).format(service.price)}</p>
                    </div>
                    {service.description && <p className="text-sm text-muted-foreground">{service.description}</p>}
                    {service.preparation_instructions && <p className="text-sm"><span className="font-medium">Preparation:</span> {service.preparation_instructions}</p>}
                    {service.turnaround_hours && <p className="flex items-center gap-1 text-xs text-muted-foreground"><Clock className="h-3 w-3" /> Typical turnaround: {service.turnaround_hours} hours</p>}
                    <Button className="mt-2 w-full" onClick={() => { requestKey.current = ""; setRequestService(service); setRequestBranch(profile.public_branches.length === 1 ? profile.public_branches[0].id : ""); setRequestConsent(false); setRequestError(""); setRequestMessage(""); }}>Request this test</Button>
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>
        )}
      </main>

      <Dialog open={Boolean(requestService)} onOpenChange={(open) => !open && !requestPending && setRequestService(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{requestMessage ? "Request received" : `Request ${requestService?.name || "a diagnostic service"}`}</DialogTitle>
            <DialogDescription>{requestMessage || "This is a request only. The facility must contact you to confirm availability, final price, and next steps."}</DialogDescription>
          </DialogHeader>
          {requestMessage ? (
            <Button onClick={() => setRequestService(null)}>Done</Button>
          ) : (
            <form onSubmit={submitDiagnosticRequest} className="space-y-4">
              <div className="space-y-2"><Label htmlFor="public-request-name">Your name</Label><Input id="public-request-name" autoComplete="name" maxLength={200} value={requestName} onChange={(event) => setRequestName(event.target.value)} required /></div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2"><Label htmlFor="public-request-email">Email</Label><Input id="public-request-email" type="email" autoComplete="email" value={requestEmail} onChange={(event) => setRequestEmail(event.target.value)} required={!requestPhone} /></div>
                <div className="space-y-2"><Label htmlFor="public-request-phone">Phone</Label><Input id="public-request-phone" type="tel" autoComplete="tel" maxLength={30} value={requestPhone} onChange={(event) => setRequestPhone(event.target.value)} required={!requestEmail} /></div>
              </div>
              {profile.public_branches.length > 1 && <div className="space-y-2"><Label>Branch</Label><Select value={requestBranch} onValueChange={setRequestBranch}><SelectTrigger><SelectValue placeholder="Choose a branch" /></SelectTrigger><SelectContent>{profile.public_branches.map((branch) => <SelectItem key={branch.id} value={branch.id}>{branch.name}{branch.location ? ` · ${branch.location}` : ""}</SelectItem>)}</SelectContent></Select></div>}
              <div className="space-y-2"><Label htmlFor="public-request-date">Preferred date (optional)</Label><Input id="public-request-date" type="date" min={new Date().toISOString().slice(0, 10)} value={requestDate} onChange={(event) => setRequestDate(event.target.value)} /></div>
              <label className="flex items-start gap-3 text-sm"><input type="checkbox" checked={requestConsent} onChange={(event) => setRequestConsent(event.target.checked)} required /><span>I agree that this facility may use my contact details to respond to this request. I understand this does not confirm an appointment, test order, availability, or final price.</span></label>
              {requestError && <p role="alert" className="text-sm text-destructive">{requestError}</p>}
              <Button type="submit" className="w-full" disabled={requestPending || !requestConsent || (profile.public_branches.length > 1 && !requestBranch)}>{requestPending ? "Submitting..." : "Send request"}</Button>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default PublicHospital;
