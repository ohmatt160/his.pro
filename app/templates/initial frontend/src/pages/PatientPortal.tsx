import { useEffect, useState, type FormEvent } from "react";
import { HeartPulse, LogOut, ShieldCheck } from "lucide-react";
import { apiClient } from "@/api/client";
import { useTenantParams } from "@/context/TenantRoutingContext";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

type Result = {
  id: string;
  order_id: string;
  kind: "LAB" | "RADIOLOGY";
  test_name: string;
  report?: string | null;
  value: string | null;
  unit: string | null;
  reference_range: string | null;
  is_abnormal: boolean;
  result_date: string | null;
  released_at: string | null;
  revision_number: number;
};

const PatientPortal = () => {
  const { facilitySlug = "" } = useTenantParams();
  const [enrollmentToken, setEnrollmentToken] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [forgotMode, setForgotMode] = useState(false);
  const [token, setToken] = useState("");
  const [results, setResults] = useState<Result[]>([]);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [facility, setFacility] = useState(facilitySlug);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const [savingPreferences, setSavingPreferences] = useState(false);
  const [preferences, setPreferences] = useState({ email_notifications: false, sms_notifications: false });

  useEffect(() => {
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    const fromFragment = fragment.get("token") || "";
    const fromReset = fragment.get("reset") || "";
    if (fromFragment || fromReset) {
      setEnrollmentToken(fromFragment);
      setResetToken(fromReset);
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    }
  }, []);

  useEffect(() => setFacility(facilitySlug), [facilitySlug]);

  useEffect(() => {
    if (!token) return;
    let active = true;
    apiClient.request<Result[]>("/patient-portal/results", {
      method: "GET", authToken: token,
    }).then((rows) => active && setResults(rows))
      .catch((loadError: unknown) => {
        if (!active) return;
        setToken("");
        setError(loadError instanceof Error ? loadError.message : "Your results could not be loaded.");
      });
    return () => { active = false; };
  }, [token]);

  useEffect(() => {
    if (!token) return;
    apiClient.request<typeof preferences>("/patient-portal/preferences", { method: "GET", authToken: token })
      .then(setPreferences)
      .catch(() => undefined);
  }, [token]);

  const savePreferences = async () => {
    if (!token) return;
    setSavingPreferences(true);
    setError("");
    try {
      const saved = await apiClient.request<typeof preferences>("/patient-portal/preferences", {
        method: "PUT", authToken: token, body: preferences,
      });
      setPreferences(saved);
      setMessage("Notification preferences saved.");
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Preferences could not be saved.");
    } finally {
      setSavingPreferences(false);
    }
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setMessage("");
    setLoading(true);
    try {
      if (resetToken) {
        const response = await apiClient.request<{ message: string }>("/patient-portal/password-reset/confirm", {
          method: "POST", authToken: null,
          body: { token: resetToken, password },
        });
        setMessage(response.message);
        setResetToken("");
        setPassword("");
      } else if (forgotMode) {
        const response = await apiClient.request<{ message: string }>("/patient-portal/password-reset/request", {
          method: "POST", authToken: null,
          body: { facility_slug: facility, email },
        });
        setMessage(response.message);
        setForgotMode(false);
      } else if (enrollmentToken) {
        const response = await apiClient.request<{ message: string }>("/patient-portal/enroll", {
          method: "POST", authToken: null,
          body: { token: enrollmentToken, password },
        });
        setMessage(response.message);
        setEnrollmentToken("");
        setPassword("");
      } else {
        const response = await apiClient.request<{ access_token: string }>("/patient-portal/login", {
          method: "POST", authToken: null,
          body: { facility_slug: facility, email, password },
        });
        setToken(response.access_token);
        setPassword("");
      }
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "The request could not be completed.");
    } finally {
      setLoading(false);
    }
  };

  if (token) {
    return (
      <main className="min-h-screen bg-background px-4 py-8 sm:px-8">
        <div className="mx-auto max-w-3xl space-y-5">
          <header className="flex items-center justify-between border-b pb-5">
            <div><p className="text-sm text-muted-foreground">{facility}</p><h1 className="text-2xl font-bold">Your test results</h1></div>
            <Button variant="outline" onClick={() => { setToken(""); setResults([]); }}><LogOut className="mr-2 h-4 w-4" />Sign out</Button>
          </header>
          <Card><CardHeader className="pb-3"><CardTitle className="text-base">Notification preferences</CardTitle><p className="text-sm text-muted-foreground">Email and SMS updates are optional. Results are never included in these messages.</p></CardHeader><CardContent className="space-y-4">
            <div className="flex items-center justify-between gap-4"><Label htmlFor="portal-email-consent">Email updates</Label><Switch id="portal-email-consent" checked={preferences.email_notifications} onCheckedChange={(checked) => setPreferences((current) => ({ ...current, email_notifications: checked }))} /></div>
            <div className="flex items-center justify-between gap-4"><Label htmlFor="portal-sms-consent">SMS updates</Label><Switch id="portal-sms-consent" checked={preferences.sms_notifications} onCheckedChange={(checked) => setPreferences((current) => ({ ...current, sms_notifications: checked }))} /></div>
            <Button type="button" variant="outline" onClick={() => void savePreferences()} disabled={savingPreferences}>{savingPreferences ? "Saving..." : "Save preferences"}</Button>
            {message && <p role="status" className="text-sm text-primary">{message}</p>}{error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          </CardContent></Card>
          {results.length ? results.map((result) => (
            <Card key={result.id}>
              <CardHeader className="pb-2"><p className="text-xs font-medium text-muted-foreground">{result.kind}</p><CardTitle className="text-base">{result.test_name}</CardTitle></CardHeader>
              <CardContent className="space-y-3">
                {result.kind === "RADIOLOGY" ? (
                  <p className="whitespace-pre-wrap text-sm">{result.report}</p>
                ) : (
                  <>
                  <div className="flex flex-wrap items-end justify-between gap-3">
                    <div>
                      <p className="text-2xl font-semibold">{result.value || "Result available"} {result.unit || ""}</p>
                      {result.reference_range ? <p className="text-sm text-muted-foreground">Reference: {result.reference_range}</p> : null}
                    </div>
                    <p className={result.is_abnormal ? "text-sm font-medium text-destructive" : "text-sm text-muted-foreground"}>{result.is_abnormal ? "Flagged for clinician review" : "No abnormal flag recorded"}</p>
                  </div>
                  </>
                )}
                <p className="text-sm text-muted-foreground">Released {result.released_at ? new Date(result.released_at).toLocaleString() : ""}{result.revision_number > 1 ? ` · Revised report ${result.revision_number}` : ""}</p>
              </CardContent>
            </Card>
          )) : <p className="py-16 text-center text-muted-foreground">No results have been released to your portal yet.</p>}
          <p className="text-xs text-muted-foreground">For clinical interpretation, contact your care team. This portal does not provide diagnoses.</p>
        </div>
      </main>
    );
  }

  return (
    <main className="grid min-h-screen place-items-center bg-background px-4 py-10">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-md bg-primary/10 text-primary"><HeartPulse className="h-5 w-5" /></div>
          <CardTitle>{enrollmentToken ? "Set up patient access" : "Patient results portal"}</CardTitle>
          <p className="text-sm text-muted-foreground"><ShieldCheck className="mr-1 inline h-4 w-4" />Private access to results released by your care team.</p>
        </CardHeader>
        <CardContent>
          <form className="space-y-4" onSubmit={submit}>
            {!enrollmentToken && !resetToken && !facilitySlug && <div className="space-y-2"><Label htmlFor="facility">Hospital workspace</Label><Input id="facility" value={facility} onChange={(event) => setFacility(event.target.value)} autoComplete="organization" required /></div>}
            {!enrollmentToken && !resetToken && <div className="space-y-2"><Label htmlFor="email">Email</Label><Input id="email" type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="username" required /></div>}
            {!forgotMode && <div className="space-y-2"><Label htmlFor="password">{enrollmentToken ? "Create password" : resetToken ? "New password" : "Password"}</Label><Input id="password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete={enrollmentToken || resetToken ? "new-password" : "current-password"} minLength={enrollmentToken || resetToken ? 8 : 1} required /></div>}
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            {message && <p role="status" className="text-sm text-primary">{message}</p>}
            <Button type="submit" className="w-full" disabled={loading || (!enrollmentToken && !resetToken && !facility)}>{loading ? "Please wait..." : forgotMode ? "Send reset link" : resetToken ? "Reset password" : enrollmentToken ? "Create portal access" : "Sign in"}</Button>
          </form>
          {!enrollmentToken && !resetToken && <Button type="button" variant="link" className="mt-3 h-auto px-0" onClick={() => { setForgotMode((current) => !current); setError(""); setMessage(""); }}>{forgotMode ? "Return to sign in" : "Forgot password?"}</Button>}
        </CardContent>
      </Card>
    </main>
  );
};

export default PatientPortal;
