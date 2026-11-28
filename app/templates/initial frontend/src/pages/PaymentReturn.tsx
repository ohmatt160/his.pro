import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CheckCircle2, Clock3, CircleAlert } from "lucide-react";
import { apiClient } from "@/api/client";
import { Button } from "@/components/ui/button";

type PaymentStatus = "PENDING" | "INITIATING" | "CHECKOUT_UNKNOWN" | "SUCCESSFUL" | "FAILED" | "REVIEW_REQUIRED" | "EXPIRED";

const PaymentReturn = () => {
  const [searchParams] = useSearchParams();
  const txRef = searchParams.get("tx_ref") || "";
  const [status, setStatus] = useState<PaymentStatus | "LOADING">("LOADING");
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!/^HIS-[A-Za-z0-9]{20,80}$/.test(txRef)) {
      setStatus("FAILED");
      return;
    }
    let active = true;
    let timer: number | undefined;
    const check = async () => {
      try {
        const result = await apiClient.get<{ status: PaymentStatus }>(
          `/billing/flutterwave/status?tx_ref=${encodeURIComponent(txRef)}`
        );
        if (!active) return;
        setStatus(result.status);
        setError(false);
        if (["PENDING", "INITIATING"].includes(result.status)) {
          timer = window.setTimeout(check, 3000);
        }
      } catch {
        if (active) {
          setError(true);
          timer = window.setTimeout(check, 5000);
        }
      }
    };
    void check();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [txRef]);

  const completed = status === "SUCCESSFUL";
  const unresolved = status === "PENDING" || status === "INITIATING" || status === "CHECKOUT_UNKNOWN" || status === "LOADING";
  const Icon = completed ? CheckCircle2 : unresolved ? Clock3 : CircleAlert;

  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-5 py-12">
      <section className="w-full max-w-md space-y-5 text-center">
        <Icon className={`mx-auto h-12 w-12 ${completed ? "text-emerald-600" : unresolved ? "text-amber-600" : "text-destructive"}`} />
        <h1 className="text-2xl font-bold">
          {completed ? "Payment confirmed" : unresolved ? "Verifying payment" : status === "REVIEW_REQUIRED" ? "Payment needs review" : "Payment not confirmed"}
        </h1>
        <p className="text-sm text-muted-foreground">
          {completed
            ? "The payment provider confirmed your transaction. You may return to HIS.Pro."
            : unresolved
              ? error ? "Status lookup is temporarily unavailable. We will keep checking." : status === "CHECKOUT_UNKNOWN" ? "The provider response was interrupted. Do not pay again; billing must review this transaction." : "Please wait while HIS.Pro confirms the transaction with the payment provider."
              : status === "REVIEW_REQUIRED"
                ? "The transaction could not be automatically matched. Contact the hospital billing team; do not pay again yet."
                : "The transaction was not confirmed. Contact the hospital billing team before retrying."}
        </p>
        <Button asChild variant="outline"><Link to="/login">Return to sign in</Link></Button>
      </section>
    </main>
  );
};

export default PaymentReturn;
