import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTenantParams } from "@/context/TenantRoutingContext";
import { useAuth } from "@/context/AuthContext";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  FlaskConical,
  Plus,
  Search,
  TestTube2,
  Users,
} from "lucide-react";
import { apiClient } from "@/api/client";
import { getPatientOptions } from "@/api/patients";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useRealtimeRefresh } from "@/hooks/useRealtimeRefresh";
import { getWorkspaceDashboardPath, getWorkspaceRoutePath } from "@/lib/facility-workspace";
import { createIdempotencyKey } from "@/lib/idempotency";
import {
  addSettledError,
  hasResourceErrors,
  settledValue,
  type ResourceErrors,
} from "@/lib/resource-loading";

type Patient = {
  id: string;
  first_name: string;
  last_name: string;
  full_name?: string;
};

type PatientListResponse = {
  patients: Patient[];
  total: number;
};

type LabTest = {
  id: string;
  name: string;
  code: string;
  description?: string | null;
  category?: string | null;
  unit?: string | null;
  reference_range?: string | null;
  price?: number | null;
  is_active: boolean;
  is_public: boolean;
  preparation_instructions?: string | null;
  turnaround_hours?: number | null;
  currency: string;
};

type LabOrder = {
  id: string;
  patient_id: string;
  test_id: string;
  ordered_by: string;
  status: "AWAITING_PAYMENT" | "PENDING" | "COLLECTED" | "IN_PROGRESS" | "COMPLETED" | "CANCELLED" | string;
  priority?: "ROUTINE" | "URGENT" | "STAT" | string | null;
  notes?: string | null;
  completed_at?: string | null;
  price_snapshot?: number | null;
  currency_snapshot?: string | null;
  invoice_id?: string | null;
  result?: LabResult | null;
  created_at: string;
};

type LabResult = {
  id: string;
  order_id: string;
  value?: string | null;
  is_abnormal?: boolean | null;
  notes?: string | null;
  status?: "DRAFT" | "RELEASED" | "AMENDED" | string;
  revision_number?: number;
  entered_by?: string | null;
  reviewed_by?: string | null;
};

type LaboratoryResource = "patients" | "tests" | "orders";

const emptyTestForm = {
  name: "",
  code: "",
  category: "",
  unit: "",
  reference_range: "",
  price: "",
  description: "",
  is_public: false,
  preparation_instructions: "",
  turnaround_hours: "",
};

const emptyOrderForm = {
  patient_id: "",
  test_id: "",
  priority: "ROUTINE",
  notes: "",
};

const emptyResultForm = {
  value: "",
  is_abnormal: false,
  notes: "",
};

const formatCurrency = (value?: number | null) =>
  new Intl.NumberFormat("en-NG", {
    style: "currency",
    currency: "NGN",
    maximumFractionDigits: 0,
  }).format(value || 0);

const Laboratory = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { facilitySlug = "", branchSlug = "" } = useTenantParams();
  const [patients, setPatients] = useState<Patient[]>([]);
  const [tests, setTests] = useState<LabTest[]>([]);
  const [orders, setOrders] = useState<LabOrder[]>([]);
  const [results, setResults] = useState<Record<string, LabResult | null>>({});
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [showTestDialog, setShowTestDialog] = useState(false);
  const [showOrderDialog, setShowOrderDialog] = useState(false);
  const [resultOrder, setResultOrder] = useState<LabOrder | null>(null);
  const [reviewingOrder, setReviewingOrder] = useState<LabOrder | null>(null);
  const [amendingOrder, setAmendingOrder] = useState<LabOrder | null>(null);
  const [amendmentReason, setAmendmentReason] = useState("");
  const [testForm, setTestForm] = useState(emptyTestForm);
  const [orderForm, setOrderForm] = useState(emptyOrderForm);
  const [resultForm, setResultForm] = useState(emptyResultForm);
  const [error, setError] = useState("");
  const [creatingOrder, setCreatingOrder] = useState(false);
  const orderCreateRef = useRef(false);
  const orderKeyRef = useRef("");
  const [dataErrors, setDataErrors] = useState<ResourceErrors<LaboratoryResource>>({});

  const dashboardPath = getWorkspaceDashboardPath(facilitySlug, branchSlug || undefined);

  const patientNames = useMemo(
    () =>
      patients.reduce<Record<string, string>>((acc, patient) => {
        acc[patient.id] =
          patient.full_name || `${patient.first_name} ${patient.last_name}`.trim();
        return acc;
      }, {}),
    [patients]
  );

  const testNames = useMemo(
    () =>
      tests.reduce<Record<string, string>>((acc, test) => {
        acc[test.id] = `${test.name} (${test.code})`;
        return acc;
      }, {}),
    [tests]
  );

  const visibleOrders = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) {
      return orders;
    }

    return orders.filter((order) => {
      const patientName = patientNames[order.patient_id] || "";
      const testName = testNames[order.test_id] || "";
      return (
        patientName.toLowerCase().includes(query) ||
        testName.toLowerCase().includes(query) ||
        order.status.toLowerCase().includes(query) ||
        (order.priority || "").toLowerCase().includes(query)
      );
    });
  }, [orders, patientNames, search, testNames]);

  const summary = useMemo(
    () => ({
      awaitingPayment: orders.filter((order) => order.status === "AWAITING_PAYMENT").length,
      pending: orders.filter((order) => order.status === "PENDING").length,
      inProgress: orders.filter((order) => order.status === "IN_PROGRESS").length,
      completed: orders.filter((order) => order.status === "COMPLETED").length,
    }),
    [orders]
  );

  const loadLaboratory = async () => {
    setLoading(true);
    try {
      const [patientResponse, testResponse, orderResponse] = await Promise.allSettled([
        getPatientOptions<Patient>(),
        apiClient.get<LabTest[]>("/laboratory/tests"),
        apiClient.get<LabOrder[]>("/laboratory/orders"),
      ]);

      const errors: ResourceErrors<LaboratoryResource> = {};
      addSettledError(errors, "patients", patientResponse, "Patients could not be loaded.");
      addSettledError(errors, "tests", testResponse, "Lab tests could not be loaded.");
      addSettledError(errors, "orders", orderResponse, "Lab orders could not be loaded.");

      const nextPatients = settledValue(patientResponse, { patients: [], total: 0 }).patients;
      const nextTests = settledValue(testResponse, []);
      const nextOrders = settledValue(orderResponse, []);

      setPatients(nextPatients);
      setTests(nextTests);
      setOrders(nextOrders);
      setDataErrors(errors);
      setResults(
        Object.fromEntries(nextOrders.map((order) => [order.id, order.result ?? null]))
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadLaboratory().catch(() => {
      setLoading(false);
    });
  }, []);

  useRealtimeRefresh({
    eventTypes: ["lab_order.*", "lab_result.*", "patient.*"],
    onRefresh: () => loadLaboratory().catch(() => undefined),
  });

  const createTest = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");

    if (!testForm.name.trim() || !testForm.code.trim()) {
      setError("Test name and code are required.");
      return;
    }

    try {
      await apiClient.post<LabTest>("/laboratory/tests", {
        name: testForm.name.trim(),
        code: testForm.code.trim().toUpperCase(),
        category: testForm.category.trim() || undefined,
        unit: testForm.unit.trim() || undefined,
        reference_range: testForm.reference_range.trim() || undefined,
        price: testForm.price ? Number(testForm.price) : undefined,
        description: testForm.description.trim() || undefined,
        is_public: testForm.is_public,
        preparation_instructions: testForm.preparation_instructions.trim() || undefined,
        turnaround_hours: testForm.turnaround_hours ? Number(testForm.turnaround_hours) : undefined,
      });
      setTestForm(emptyTestForm);
      setShowTestDialog(false);
      await loadLaboratory();
    } catch (testError) {
      setError(testError instanceof Error ? testError.message : "Test creation failed.");
    }
  };

  const createOrder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (orderCreateRef.current) {
      return;
    }
    setError("");

    if (!orderForm.patient_id || !orderForm.test_id) {
      setError("Patient and test are required.");
      return;
    }

    orderCreateRef.current = true;
    setCreatingOrder(true);
    orderKeyRef.current ||= createIdempotencyKey("lab-order");
    try {
      await apiClient.request<LabOrder>("/laboratory/orders", {
        method: "POST",
        headers: { "Idempotency-Key": orderKeyRef.current },
        body: {
          patient_id: orderForm.patient_id,
          test_id: orderForm.test_id,
          priority: orderForm.priority,
          notes: orderForm.notes.trim() || undefined,
        },
      });
      setOrderForm(emptyOrderForm);
      setShowOrderDialog(false);
      orderKeyRef.current = "";
      await loadLaboratory();
    } catch (orderError) {
      setError(orderError instanceof Error ? orderError.message : "Order creation failed.");
    } finally {
      orderCreateRef.current = false;
      setCreatingOrder(false);
    }
  };

  const updateOrderStatus = async (order: LabOrder, status: string) => {
    await apiClient.put<LabOrder>(`/laboratory/orders/${order.id}`, { status });
    await loadLaboratory();
  };

  const releaseResult = async (order: LabOrder) => {
    setError("");
    try {
      await apiClient.post(`/laboratory/results/${order.id}/release`, {});
      setReviewingOrder(null);
      await loadLaboratory();
    } catch (releaseError) {
      setError(releaseError instanceof Error ? releaseError.message : "Result release failed.");
    }
  };

  const amendResult = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!amendingOrder || amendmentReason.trim().length < 5) return;
    setError("");
    try {
      await apiClient.post(`/laboratory/results/${amendingOrder.id}/amend`, {
        ...resultForm,
        value: resultForm.value.trim() || undefined,
        notes: resultForm.notes.trim() || undefined,
        reason: amendmentReason.trim(),
      });
      setAmendingOrder(null);
      setAmendmentReason("");
      setResultForm(emptyResultForm);
      await loadLaboratory();
    } catch (amendError) {
      setError(amendError instanceof Error ? amendError.message : "Result amendment failed.");
    }
  };

  const saveResult = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!resultOrder) {
      return;
    }

    setError("");
    if (!resultForm.value.trim() && !resultForm.notes.trim()) {
      setError("Enter a result value or result note.");
      return;
    }

    try {
      await apiClient.post<LabResult>(`/laboratory/results/${resultOrder.id}`, {
        value: resultForm.value.trim() || undefined,
        is_abnormal: resultForm.is_abnormal,
        notes: resultForm.notes.trim() || undefined,
      });
      setResultForm(emptyResultForm);
      setResultOrder(null);
      await loadLaboratory();
    } catch (resultError) {
      setError(resultError instanceof Error ? resultError.message : "Result entry failed.");
    }
  };

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b border-border bg-card/80 px-6 py-4 backdrop-blur-lg">
        <div className="mx-auto flex max-w-7xl flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <Button
              variant="ghost"
              className="mb-2 -ml-3 gap-2 text-muted-foreground"
              onClick={() => navigate(dashboardPath)}
            >
              <ArrowLeft className="h-4 w-4" /> Dashboard
            </Button>
            <h1 className="text-2xl font-extrabold tracking-tight">Laboratory</h1>
            <p className="text-sm text-muted-foreground">
              Manage lab tests, patient orders, and results.
            </p>
          </div>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => setShowTestDialog(true)}>
              <Plus className="mr-2 h-4 w-4" /> Lab Test
            </Button>
            <Button
              onClick={() => {
                orderKeyRef.current = createIdempotencyKey("lab-order");
                setShowOrderDialog(true);
              }}
              className="gradient-cta gap-2 border-0 text-primary-foreground"
            >
              <Plus className="h-4 w-4" /> New Order
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 p-6">
        {hasResourceErrors(dataErrors) && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
            Some laboratory data could not be loaded. Available sections are still usable.
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <Metric label="Active Tests" value={String(tests.length)} icon={TestTube2} />
          <Metric label="Awaiting Payment" value={String(summary.awaitingPayment)} icon={AlertTriangle} />
          <Metric label="Pending" value={String(summary.pending)} icon={FlaskConical} />
          <Metric label="In Progress" value={String(summary.inProgress)} icon={AlertTriangle} />
          <Metric label="Completed" value={String(summary.completed)} icon={CheckCircle2} />
        </div>

        <div className="grid gap-6 xl:grid-cols-[1fr_360px]">
          <Card className="border-border/60">
            <CardHeader>
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <CardTitle className="text-base">Lab Orders</CardTitle>
                <div className="relative">
                  <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="Search patient, test, status"
                    className="w-full pl-9 sm:w-72"
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent>
              {loading ? (
                <p className="py-12 text-center text-sm text-muted-foreground">
                  Loading lab workspace...
                </p>
              ) : visibleOrders.length === 0 ? (
                <EmptyState />
              ) : (
                <div className="space-y-2">
                  {visibleOrders.map((order, index) => {
                    const result = results[order.id];
                    return (
                      <motion.div
                        key={order.id}
                        initial={{ opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: index * 0.03 }}
                        className="grid gap-3 rounded-xl border border-border/60 p-4 transition-colors hover:border-primary/30 lg:grid-cols-[1.2fr_1fr_.8fr_auto]"
                      >
                        <div>
                          <p className="font-semibold text-foreground">
                            {patientNames[order.patient_id] || "Unknown patient"}
                          </p>
                          <p className="text-xs text-muted-foreground">
                            {testNames[order.test_id] || "Unknown test"}
                          </p>
                          {result?.value && (
                            <p className="mt-2 text-xs text-muted-foreground">
                              Result: <span className="font-medium text-foreground">{result.value}</span>
                              {result.is_abnormal ? " · Abnormal" : ""}
                              {result.status === "DRAFT" ? " · Draft, not released" : result.revision_number ? ` · Version ${result.revision_number}` : ""}
                            </p>
                          )}
                          {result?.notes && <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{result.notes}</p>}
                        </div>
                        <div>
                          <StatusBadge status={order.status} />
                          <p className="mt-1 text-xs text-muted-foreground">
                            Priority {order.priority || "ROUTINE"}
                          </p>
                          {order.price_snapshot != null && (
                            <p className="mt-1 text-xs text-muted-foreground">
                              Ordered price: {new Intl.NumberFormat("en-NG", {
                                style: "currency",
                                currency: order.currency_snapshot || "NGN",
                              }).format(order.price_snapshot)}
                            </p>
                          )}
                          {order.status === "AWAITING_PAYMENT" && (
                            <p className="mt-1 text-xs font-medium text-amber-700">Processing starts after billing records full payment.</p>
                          )}
                        </div>
                        <div className="text-sm text-muted-foreground">
                          {order.notes || "No notes"}
                        </div>
                        <div className="flex flex-wrap gap-2 lg:justify-end">
                          {result?.status === "DRAFT" && ["ADMIN", "BRANCH_ADMIN", "DOCTOR"].includes(user?.role?.toUpperCase() || "") && result.entered_by !== user?.id && (
                            <Button variant="outline" onClick={() => setReviewingOrder(order)}>
                              Review & Release
                            </Button>
                          )}
                          {result && ["RELEASED", "AMENDED"].includes(result.status || "") && ["ADMIN", "BRANCH_ADMIN", "DOCTOR"].includes(user?.role?.toUpperCase() || "") && result.reviewed_by !== user?.id && (
                            <Button variant="outline" onClick={() => {
                              setError("");
                              setAmendingOrder(order);
                              setResultForm({ value: result.value || "", is_abnormal: Boolean(result.is_abnormal), notes: result.notes || "" });
                              setAmendmentReason("");
                            }}>
                              Amend
                            </Button>
                          )}
                          {order.status === "PENDING" && (
                            <Button variant="outline" onClick={() => updateOrderStatus(order, "COLLECTED")}>
                              Collect
                            </Button>
                          )}
                          {order.status === "COLLECTED" && (
                            <Button variant="outline" onClick={() => updateOrderStatus(order, "IN_PROGRESS")}>
                              Start
                            </Button>
                          )}
                          {order.status !== "AWAITING_PAYMENT" && order.status !== "RESULT_REVIEW" && order.status !== "COMPLETED" && order.status !== "CANCELLED" && (
                            <Button
                              onClick={() => {
                                setError("");
                                setResultOrder(order);
                              }}
                            >
                              Enter Result
                            </Button>
                          )}
                        </div>
                      </motion.div>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>

          <Card className="border-border/60">
            <CardHeader>
              <CardTitle className="text-base">Test Catalogue</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {tests.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted-foreground">
                  No lab tests configured.
                </p>
              ) : (
                tests.map((test) => (
                  <div key={test.id} className="rounded-xl border border-border/60 p-3">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="font-semibold text-foreground">{test.name}</p>
                        <p className="text-xs text-muted-foreground">{test.code}</p>
                      </div>
                      <p className="text-sm font-semibold">{formatCurrency(test.price)}</p>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      {test.category || "General"}{test.unit ? ` · ${test.unit}` : ""}
                    </p>
                    {test.reference_range && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        Ref: {test.reference_range}
                      </p>
                    )}
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>

        <div className="flex justify-end">
          <Button asChild variant="outline" className="gap-2">
            <Link to={getWorkspaceRoutePath(facilitySlug, "patients", branchSlug || undefined)}>
              <Users className="h-4 w-4" /> Patient Registry
            </Link>
          </Button>
        </div>
      </main>

      <Dialog open={showTestDialog} onOpenChange={setShowTestDialog}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Create Lab Test</DialogTitle>
            <DialogDescription>Add a test to the laboratory catalogue.</DialogDescription>
          </DialogHeader>
          <form onSubmit={createTest} className="grid gap-4 pt-2 sm:grid-cols-2">
            <Field label="Name" value={testForm.name} onChange={(value) => setTestForm((current) => ({ ...current, name: value }))} required />
            <Field label="Code" value={testForm.code} onChange={(value) => setTestForm((current) => ({ ...current, code: value }))} required />
            <Field label="Category" value={testForm.category} onChange={(value) => setTestForm((current) => ({ ...current, category: value }))} />
            <Field label="Unit" value={testForm.unit} onChange={(value) => setTestForm((current) => ({ ...current, unit: value }))} />
            <Field label="Reference Range" value={testForm.reference_range} onChange={(value) => setTestForm((current) => ({ ...current, reference_range: value }))} />
            <Field label="Price" type="number" value={testForm.price} onChange={(value) => setTestForm((current) => ({ ...current, price: value }))} />
            <div className="sm:col-span-2">
              <Label>Description</Label>
              <Textarea
                className="mt-1.5"
                value={testForm.description}
                onChange={(event) => setTestForm((current) => ({ ...current, description: event.target.value }))}
              />
            </div>
            <div className="flex items-center gap-2 sm:col-span-2">
              <Checkbox
                id="lab-test-public"
                checked={testForm.is_public}
                onCheckedChange={(checked) => setTestForm((current) => ({ ...current, is_public: checked === true }))}
              />
              <Label htmlFor="lab-test-public">Publish in public diagnostic catalogue</Label>
            </div>
            <Field label="Preparation Instructions" value={testForm.preparation_instructions} onChange={(value) => setTestForm((current) => ({ ...current, preparation_instructions: value }))} />
            <Field label="Turnaround (hours)" type="number" value={testForm.turnaround_hours} onChange={(value) => setTestForm((current) => ({ ...current, turnaround_hours: value }))} />
            {error && <FormError message={error} />}
            <DialogActions onCancel={() => setShowTestDialog(false)} submitLabel="Create Test" />
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={showOrderDialog} onOpenChange={setShowOrderDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New Lab Order</DialogTitle>
            <DialogDescription>Request a lab test for a patient.</DialogDescription>
          </DialogHeader>
          <form onSubmit={createOrder} className="space-y-4 pt-2">
            <SelectField
              label="Patient"
              value={orderForm.patient_id}
              placeholder="Select patient"
              options={patients.map((patient) => ({
                value: patient.id,
                label: patientNames[patient.id],
              }))}
              onChange={(value) => setOrderForm((current) => ({ ...current, patient_id: value }))}
            />
            <SelectField
              label="Test"
              value={orderForm.test_id}
              placeholder="Select test"
              options={tests.map((test) => ({ value: test.id, label: testNames[test.id] }))}
              onChange={(value) => setOrderForm((current) => ({ ...current, test_id: value }))}
            />
            <SelectField
              label="Priority"
              value={orderForm.priority}
              options={[
                { value: "ROUTINE", label: "Routine" },
                { value: "URGENT", label: "Urgent" },
                { value: "STAT", label: "Stat" },
              ]}
              onChange={(value) => setOrderForm((current) => ({ ...current, priority: value }))}
            />
            <div>
              <Label>Notes</Label>
              <Textarea
                className="mt-1.5"
                value={orderForm.notes}
                onChange={(event) => setOrderForm((current) => ({ ...current, notes: event.target.value }))}
              />
            </div>
            {error && <FormError message={error} />}
            <DialogActions
              onCancel={() => setShowOrderDialog(false)}
              submitLabel={creatingOrder ? "Creating..." : "Create Order"}
              disabled={creatingOrder}
            />
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(resultOrder)} onOpenChange={(open) => !open && setResultOrder(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Enter Lab Result</DialogTitle>
            <DialogDescription>
              {resultOrder ? testNames[resultOrder.test_id] || "Lab order" : "Lab order"}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={saveResult} className="space-y-4 pt-2">
            <Field label="Result Value" value={resultForm.value} onChange={(value) => setResultForm((current) => ({ ...current, value }))} />
            <div className="flex items-center gap-2 rounded-lg border border-border/60 p-3">
              <Checkbox
                checked={resultForm.is_abnormal}
                onCheckedChange={(checked) =>
                  setResultForm((current) => ({ ...current, is_abnormal: checked === true }))
                }
                id="is_abnormal"
              />
              <Label htmlFor="is_abnormal" className="text-sm font-medium">
                Flag as abnormal
              </Label>
            </div>
            <div>
              <Label>Result Notes</Label>
              <Textarea
                className="mt-1.5"
                value={resultForm.notes}
                onChange={(event) => setResultForm((current) => ({ ...current, notes: event.target.value }))}
              />
            </div>
            {error && <FormError message={error} />}
            <DialogActions onCancel={() => setResultOrder(null)} submitLabel="Save Result" />
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(reviewingOrder)} onOpenChange={(open) => !open && setReviewingOrder(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Review diagnostic result</DialogTitle>
            <DialogDescription>{reviewingOrder ? `${patientNames[reviewingOrder.patient_id] || "Patient"} · ${testNames[reviewingOrder.test_id] || "Lab order"}` : "Lab order"}</DialogDescription>
          </DialogHeader>
          {reviewingOrder && results[reviewingOrder.id] && (
            <div className="space-y-3 rounded-lg border border-border p-4 text-sm">
              <p><span className="text-muted-foreground">Result:</span> {results[reviewingOrder.id]?.value || "Not recorded"}</p>
              <p><span className="text-muted-foreground">Flag:</span> {results[reviewingOrder.id]?.is_abnormal ? "Abnormal" : "Not flagged abnormal"}</p>
              <p className="whitespace-pre-wrap"><span className="text-muted-foreground">Notes:</span> {results[reviewingOrder.id]?.notes || "None"}</p>
              <p className="text-xs text-amber-700">Releasing records your review and makes this result available to the care team.</p>
            </div>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setReviewingOrder(null)}>Cancel</Button>
            <Button disabled={!reviewingOrder} onClick={() => reviewingOrder && releaseResult(reviewingOrder)}>Release result</Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(amendingOrder)} onOpenChange={(open) => !open && setAmendingOrder(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Amend released result</DialogTitle>
            <DialogDescription>The current released version is retained in the audit history.</DialogDescription>
          </DialogHeader>
          <form onSubmit={amendResult} className="space-y-4">
            <Field label="Corrected Result" value={resultForm.value} onChange={(value) => setResultForm((current) => ({ ...current, value }))} />
            <div className="flex items-center gap-2"><Checkbox checked={resultForm.is_abnormal} onCheckedChange={(checked) => setResultForm((current) => ({ ...current, is_abnormal: checked === true }))} id="amend-result-abnormal" /><Label htmlFor="amend-result-abnormal">Flag as abnormal</Label></div>
            <div><Label>Interpretation / Notes</Label><Textarea value={resultForm.notes} onChange={(event) => setResultForm((current) => ({ ...current, notes: event.target.value }))} /></div>
            <div><Label>Reason for amendment *</Label><Textarea required minLength={5} value={amendmentReason} onChange={(event) => setAmendmentReason(event.target.value)} /></div>
            {error && <FormError message={error} />}
            <DialogActions onCancel={() => setAmendingOrder(null)} submitLabel="Save amendment" />
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
};

const Metric = ({
  label,
  value,
  icon: Icon,
}: {
  label: string;
  value: string;
  icon: React.ElementType;
}) => (
  <Card className="border-border/60">
    <CardContent className="flex items-center gap-4 p-5">
      <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-primary/10">
        <Icon className="h-5 w-5 text-primary" />
      </div>
      <div>
        <p className="text-2xl font-extrabold">{value}</p>
        <p className="text-xs text-muted-foreground">{label}</p>
      </div>
    </CardContent>
  </Card>
);

const EmptyState = () => (
  <div className="py-16 text-center">
    <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-muted">
      <FlaskConical className="h-6 w-6 text-muted-foreground" />
    </div>
    <p className="font-semibold text-foreground">No lab orders found</p>
    <p className="mt-1 text-sm text-muted-foreground">
      Create a test and order it for a patient.
    </p>
  </div>
);

const StatusBadge = ({ status }: { status: string }) => {
  const variant =
    status === "COMPLETED"
      ? "bg-emerald-500/10 text-emerald-700"
      : status === "IN_PROGRESS"
        ? "bg-amber-500/10 text-amber-700"
        : status === "CANCELLED"
          ? "bg-destructive/10 text-destructive"
          : "bg-primary/10 text-primary";

  return (
    <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${variant}`}>
      {status.replace("_", " ")}
    </span>
  );
};

const Field = ({
  label,
  value,
  onChange,
  type = "text",
  required,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  required?: boolean;
}) => (
  <div>
    <Label>
      {label}
      {required ? " *" : ""}
    </Label>
    <Input
      className="mt-1.5"
      type={type}
      min={type === "number" ? "0" : undefined}
      step={type === "number" ? "0.01" : undefined}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      required={required}
    />
  </div>
);

const SelectField = ({
  label,
  value,
  placeholder,
  options,
  onChange,
}: {
  label: string;
  value: string;
  placeholder?: string;
  options: Array<{ value: string; label: string }>;
  onChange: (value: string) => void;
}) => (
  <div>
    <Label>{label}</Label>
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="mt-1.5">
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  </div>
);

const DialogActions = ({
  onCancel,
  submitLabel,
  disabled = false,
}: {
  onCancel: () => void;
  submitLabel: string;
  disabled?: boolean;
}) => (
  <div className="flex gap-3 sm:col-span-2">
    <Button type="button" variant="outline" className="flex-1" onClick={onCancel}>
      Cancel
    </Button>
    <Button type="submit" disabled={disabled} className="gradient-cta flex-1 border-0 text-primary-foreground">
      {submitLabel}
    </Button>
  </div>
);

const FormError = ({ message }: { message: string }) => (
  <p className="rounded-lg border border-destructive/20 bg-destructive/10 px-3 py-2 text-sm text-destructive sm:col-span-2">
    {message}
  </p>
);

export default Laboratory;
