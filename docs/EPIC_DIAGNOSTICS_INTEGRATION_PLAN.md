# Diagnostics Platform Integration Plan

## Purpose

This document turns the Epic Medical Diagnostics requirements brief and the two Stitch prototypes into a product and technical planning baseline for HIS.Pro. The hospital declined the original contract, so this is not a commitment to deliver a bespoke Epic system. The recommendation is to build reusable, tenant-configurable capabilities for HIS.Pro, using the brief as a real-world product input. The implementation checkpoint below tracks the currently approved engineering work; customer-specific commercial commitments remain separate.

## Product Recommendation

Build the diagnostics capability as a set of connected workflows inside HIS.Pro, with a public front desk and patient results experience connected to the same tenant-scoped system of record. HIS.Pro remains authoritative for facility and branch identity, patients, orders, invoices, payment status, inventory, reports, access decisions, and audit history.

Keep the public discovery/community concept separate from the diagnostics launch scope. It may later use the same facility/service publication contracts, but social reviews, public staff ratings, telehealth, biometric telemetry, and a multi-hospital marketplace are not prerequisites for the diagnostics workflow.

Use the Epic-specific domain and branding as configuration for a tenant, not as hard-coded behavior. Domain, mail, hosting, data ownership, and any continuing service costs require an explicit operational agreement before production rollout.

## Evidence Reviewed

- `Requirement brief (1).docx`, supplied by the user, covering public front desk, patient registration, appointments, payment, diagnostic worklists, results, paid guidance, inventory/audit, roles, security, SEO, migration, ownership, and handover.
- Stitch project `16271421186021655983`, containing the CareNexus patient discovery/community screens, hospital/staff profiles, and booking concept.
- Stitch project `6206300714227781209`, containing the Epic Diagnostics screens: patient result portal, service directory/intake, payment clearance, inventory/audit, and a lab worklist.
- HIS.Pro route/model/service inventory and current internal roadmap/business workflow documentation. This was a source review, not a full code audit or production security assessment.

## Capability Gap Assessment

Status meanings: **Present** means an internal capability exists in the current HIS.Pro source/documentation; **Partial** means an adjacent building block exists but the requested end-to-end workflow is incomplete; **Missing** means no matching supported workflow was found in this review; **Decision** means product or operational policy must be agreed before implementation.

| Requirement area | Status | Current HIS.Pro evidence and gap |
|---|---|---|
| Tenant, branch, roles, audit foundations | Present / Partial | Tenant and branch scope, role checks, audit events, idempotent writes, and staff billing role exist. The operational/security evidence still needs a production-like test and acceptance gate. |
| Public facility profile | Partial | Public facility workspace and configurable public profiles exist. This is not yet the complete patient-facing front desk in the brief. |
| Public service catalogue | Partial | Publicly listed lab tests are now exposed from the tenant's service catalogue with branch availability and server-owned prices. Preparation guidance, turnaround, effective-dated pricing, and a unified orderable catalogue remain. |
| Public appointment or diagnostic intake | Partial; request intake implemented | A public enquiry can now be submitted idempotently for a published test and public branch, then reviewed by authorized staff in a paginated, branch-scoped queue. It does not create a patient, appointment, order, or invoice, and acceptance is not booking confirmation. Availability and confirmed appointment workflows remain. Contact-data retention/cleanup policy and implementation are release gates. |
| Patient registration and duplicate handling | Present internally / Missing publicly | Staff-side patient creation is tenant/branch scoped and idempotent. A secure patient account, identity proofing/linking, and self-service registration flow are not present. |
| Unified diagnostic order and financial gate | Partial | Invoices/payments and laboratory/radiology orders exist as separate module workflows. The brief requires a reliable rule that eligible routine orders cannot enter department worklists before verified clearance or a recorded supervisor override. This end-to-end invariant needs specification and implementation. |
| Manual payments and receipts | Partial | Staff can record invoice payments and retrieve private receipts. Refund/credit-note workflows are documented as absent. Waivers, cash-close/reconciliation, and payment-method policy need agreement. |
| Online payment | Implemented in staging source; deployment gated | Flutterwave hosted checkout now has tenant-scoped, idempotent payment attempts; fixed-host checkout URL validation; signed webhook plus server-to-server transaction verification; exact amount/currency/reference matching; duplicate transaction protection; atomic invoice settlement/audit; and no PHI in the public status response. It remains disabled until deployment secrets and the provider webhook are configured. Full sandbox/live acceptance is still required. |
| Laboratory worklist and results | Partial; review/release baseline implemented | Result entry now creates a draft, marks the order for result review, and suppresses patient-ready notifications until a different authorized doctor/admin releases it. Release and amendments are audited, and prior released versions are stored append-only. LIS integration, critical-value escalation, result revocation, and acceptance testing remain. |
| Radiology and other modalities | Partial; report review/release implemented | Report drafts no longer complete orders or notify patients. A different authorized clinician must release; release is audited and creates immutable revisions. Amendments require a reason. DICOM modality worklist, LIS/middleware, HL7/FHIR, and vendor connectivity remain to be assessed. |
| Secure patient results portal | Partial | Separate patient credentials, staff-issued single-use enrollment links, short-lived patient-only JWTs, patient/facility-scoped released results, and single-use email password recovery with immediate token revocation are implemented. Drafts and other-patient results are excluded; during an amendment, the previous released radiology report remains visible. Recovery email configuration, result downloads, and production acceptance remain. |
| Email/SMS/WhatsApp result notices | Partial / Decision | Internal patient notifications now reconcile OhmattOS outbox success/retry/dead state back to tenant-owned notification records. Delivery still requires OhmattOS provider credentials/features, tenant configuration, consent/preferences, retries, and message template verification; notification text must not reveal results or diagnoses. WhatsApp result sharing requires a specific security and policy review. |
| Paid professional guidance | Missing as a patient workflow | Internal consultations exist, but public request, qualified clinician routing, fee collection, appointment, and advice documentation are not shown as one workflow. The system must not diagnose or prescribe tests autonomously. |
| Inventory master and current stock | Partial | Inventory items, current quantities, reorder levels, suppliers, and locked/idempotent quantity changes exist. |
| Inventory movement, lots, and reconciliation | Partial | Tenant/branch stock lots now carry independent expiry and quantity, issues use FEFO and exclude expired stock, admin transfers move lots atomically, and physical counts reconcile a batch through idempotent audited ledger adjustments. Damage/return disposition workflows and consumption-to-service variance reporting remain. |
| Management dashboard and audit reports | Partial | Operational dashboard, billing/inventory reports, and audit endpoints exist. Diagnostics revenue-to-consumption reconciliation and management views need definition and data support. |
| Content management and SEO | Partial | Facility public profile content exists. About/team/equipment/corporate/health-information pages, sitemap/analytics, metadata and redirect plan require a content/SEO plan. |
| Import/export and continuity | Partial | HIS.Pro has tenant-scoped migration validation/import jobs and export foundations. A real source-system mapping, representative rehearsal, reconciliation, recovery/rollback, and sign-off are still required. |
| Domain, Zoho email, ownership, handover | Decision / Operational | The brief names `epicmedicaldiagnostics.com.ng` and requires Zoho continuity, account ownership, source/database access, costs, support, and handover. These are deployment and commercial decisions, not assumptions to encode into HIS.Pro. |

## Stitch Prototype Review

### Epic Diagnostics Digital Platform

Useful workflow coverage: service discovery, intake, payment clearance, department worklist, inventory, and result retrieval. Treat all patient names, identifiers, clinical values, prices, phone/bank details, service times, provider integrations, turnaround claims, accreditation statements, payment statuses, and live metrics as sample content until independently verified.

The prototype visually compresses order, payment, analyzer, approval, and release steps. The production design must show the actual status and responsible role at each step. It must also handle partial payment, failed/reversed payment, approved override, specimen rejection, recollection, critical result escalation, amended report, duplicate identity, and notification failure.

### CareNexus Community Portal

Useful as a later patient discovery and provider-publication concept. Do not include social/community, staff rankings, telehealth, biometric streams, or cross-provider patient records in the initial diagnostics release. Live capacity, wait times, staff availability, reviews, and real-time HIS synchronization may only be displayed when backed by a defined source, permission, freshness indicator, and operational owner.

## Recommended Delivery Sequence

## Implementation Checkpoint

- [x] Add a default-off Flutterwave checkout and server-verified webhook settlement path for staff-created invoice payments.
- [x] Keep manual cashier payments separate and prevent them from racing an active hosted checkout.
- [x] Preserve tenant/branch checks for checkout creation and staff status reads; public return status reveals only a coarse state through a high-entropy reference.
- [x] Add atomic settlement audit and payment replay/mismatch tests.
- [x] Treat an inconclusive checkout network response as unresolved, block further/manual invoice payment, and allow a verified webhook to reconcile it. This avoids generating a second charge link when the provider outcome is unknown.
- [x] Separate lab result drafts from release, require an independent reviewer, and retain released snapshots for amendments.
- [x] Add branch-scoped review controls to both frontends and update the end-to-end result workflow test.
- [x] Add tenant/branch-scoped inventory locations, an append-only movement ledger, migration opening balances, required adjustment reasons, actor/audit capture, and paginated history in both frontends.
- [x] Add tenant-scoped inventory lots with expiry-aware receipts and FEFO issue allocation, atomic idempotent branch lot transfers, transfer audit history, and medication batch fields in both frontends.
- [x] Add batch-level physical stock counts with tenant/branch enforcement, locked aggregate reconciliation, idempotency, audit details, and count controls in both frontends.
- [x] Add single-use patient portal password recovery, rate limits, email reset delivery, and immediate invalidation of prior patient access tokens.
- [x] Synchronize OhmattOS outbox delivery outcomes to tenant-owned patient notification status records.
- [x] Add isolated patient portal identities, staff-attested one-use enrollment, short-lived patient-only access tokens, and released lab result retrieval with patient/facility scoping.
- [x] Add public diagnostic enquiry intake with consent capture, server-side catalogue/price resolution, tenant-scoped idempotency, anti-abuse rate limiting, and a paginated tenant/branch-scoped staff review queue.
- [x] Require independent radiology report review/release, preserve report revisions and amendment reasons, and expose only released radiology reports in the patient portal.
- [ ] Configure provider credentials and HTTPS webhook URL in the backend secret manager, then run Flutterwave sandbox end-to-end tests.
- [ ] Complete public catalogue lifecycle, appointment confirmation, and intake-request retention/cleanup under an approved hospital/legal retention policy.
- [ ] Configure and verify SMTP/OhmattOS notification delivery, settle consent and retention policy, implement damage/return inventory disposition, and rehearse tenant migration with reconciliation and rollback.

When enabling the provider, set `FLUTTERWAVE_ENABLED=true`, backend-only `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_SECRET_HASH`, `PUBLIC_APP_ORIGIN`, and `FLUTTERWAVE_WEBHOOK_URL`. Register the webhook URL with Flutterwave and verify a signed test event before enabling real collections. Never place provider secrets in Vercel frontend variables.

### Phase 0: Confirm the Product Brief

- Treat Epic's requirements as input for a reusable HIS.Pro diagnostics capability, not as a signed customer commitment.
- Choose the first target persona and operational site for validation (for example, a lab-only tenant or an existing HIS.Pro pilot facility).
- Confirm whether public booking is a request awaiting staff confirmation or a confirmed slot; identify who owns availability.
- Confirm whether routine worklist release is gated by full payment, approved partial payment, insurer authorization, or a documented override.
- Name the accountable clinical owner for result review, critical-result notification, correction, and release.

### Phase 1: Map Existing Behavior and Domain Contracts

- Map each brief requirement to a current route, model, UI screen, test, and owner; distinguish source code from roadmap statements.
- Define one canonical tenant-scoped service catalogue used by public display, order creation, pricing, billing, and branch availability.
- Define the diagnostic encounter/order aggregate and lifecycle without allowing public clients to set tenant, price, payment status, result status, or department authorization.
- Define patient identity matching and safe duplicate review. Never auto-merge on name or phone alone.
- Define data classification, access policy, retention, consent, and audit events for demographics, orders, results, payment references, and inventory.

### Phase 2: UX and Technical Design

- Design public service browsing, enquiry/appointment request, patient identity/account recovery, payment pending/success/failure, result unavailable/ready/revised, and accessible mobile states.
- Design staff registration, cashier reconciliation, department worklist, override approval, specimen collection, analyzer/result entry, review/sign-off, release/correction, and inventory movement/count screens.
- Specify APIs and state transitions, idempotency keys, concurrency controls, notification outbox, audit records, and integration failure behavior.
- Specify managed edge WAF/rate-limit controls and application authorization separately; an application middleware alone is not a complete WAF.
- Decide whether launch requires LIS/analyzer integration. Start with a validated manual workflow if not; do not claim live integration.

### Phase 3: Build One Vertical Slice

Recommended first slice: **staff-created or patient-requested diagnostic order → price snapshot → payment recorded through a supported method → authorized department queue → result draft → qualified review/sign-off → controlled release → patient notification and authenticated retrieval**.

Start with staff-mediated ordering and existing manual payment if online payment policy/provider is not yet selected. Keep public service browsing informational until its catalogue is authoritative. Add online booking/payment only after availability and payment contracts are defined.

### Phase 4: Inventory and Operational Controls

- Add append-only stock movements with actor, time, reason, source order, branch/location, lot/batch, expiry, and before/after quantity.
- Add receiving, issue, transfer, adjustment, damage, expiry, return, physical count, and approval rules.
- Reconcile service counts to expected consumables only where a clinical/operations owner defines the consumption rules.
- Keep inventory errors from silently blocking emergency care; define documented override and post-event reconciliation policy.

### Phase 5: Pilot, Migration, and Release Gate

- Seed a non-production tenant with synthetic data and test isolation across tenants, branches, roles, and patients.
- Test retries, concurrency, payment callback replay/signature failures, failed notifications, result correction, recovery, and export/import reconciliation.
- Run workflow acceptance with front desk, billing, lab, clinical signatory, inventory, and management users.
- Confirm domain/DNS/SSL, Zoho mail continuity, backups and restore, monitoring, WAF rules, incident response, costs, ownership, training, support, and rollback.
- Enable features per tenant only after their individual security, data, operations, and support gates pass.

## Non-Negotiable Design Rules

1. Tenant and branch identity comes from authenticated server-side context and immutable IDs, never from a public form or facility slug alone.
2. Every patient, order, invoice, result, file, stock movement, job, event, and export is tenant-scoped; branch behavior is explicit and tested.
3. Payment is confirmed only from a verified provider callback or an authorized staff-recorded method. Callbacks are signed, replay-safe, idempotent, and reconciled.
4. A result is not released merely because a value was entered. Draft, reviewed, approved, released, revised, and revoked states have named permissions and durable audit history.
5. Patient-facing result access uses strong identity verification, least privilege, short-lived authorized downloads, and no guessable public URLs. Notifications contain no result values.
6. Clinical overrides require a permitted actor, reason, supporting context, and audit event; emergency safety policy is defined with clinicians.
7. Public service details are drawn from an authorized catalogue with effective prices and branch availability; clients cannot submit arbitrary prices or services.
8. External system integrations are optional, versioned, observable, and fail safely. Do not imply a DICOM/LIS/HL7/FHIR integration until it is implemented and validated.

## Decisions Needed Before Feature Implementation

These can be resolved during planning; none blocks the initial gap assessment.

1. Is the first release intended for all HIS.Pro tenants or a diagnostics-focused facility profile?
2. Is patient booking confirmed online or submitted as a request for staff confirmation?
3. Which payment methods are in scope first: staff-recorded cash/transfer/POS, online provider, insurer authorization, or a staged combination?
4. Who is clinically accountable for reviewing and releasing each class of result, and what is the critical-result escalation path?
5. Does the first pilot need analyzer/LIS/DICOM integration, or will staff use a controlled manual worklist first?
6. Which branches, inventory locations, stock categories, and consumption rules are needed for the first pilot?
7. Should patient accounts be independent HIS.Pro identities, or federated through an identity service? Whichever is chosen, staff identity and patient identity must remain separate authorization domains.
8. Who owns production domain, hosting, mail, payment-provider, and support accounts, and what recurring costs are acceptable?

## Planning Exit Criteria

Planning is complete when the CEO/product owner and clinical/operations representatives have approved:

- an in-scope requirement list and explicitly deferred items;
- a workflow map with roles, states, exception paths, and business rules;
- the patient identity, privacy, consent, data retention, and result-release policy;
- payment/financial-clearance policy and provider scope;
- a tenant/branch data model and integration boundary;
- screen/API contracts, acceptance tests, security tests, and pilot/recovery plan;
- the operational ownership, domain, email continuity, cost, and support plan.

Only then should implementation tickets be committed. Each ticket should map to an approved requirement and include tenant/branch isolation tests where data is involved.
