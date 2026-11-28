"""Server-side Flutterwave checkout and payment reconciliation."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, or_

from app.extensions import db_session
from app.models.billing import Invoice, Payment, PaymentAttempt
from app.models.lab import LabOrder


class FlutterwaveError(Exception):
    pass


class FlutterwaveService:
    API_BASE = "https://api.flutterwave.com/v3"

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC).replace(tzinfo=None)

    @staticmethod
    def _audit_attempt(attempt: PaymentAttempt, action: str, reason: str | None = None) -> None:
        from app.services.audit_log_service import AuditLogService
        AuditLogService.log_action(
            user_id=attempt.requested_by_user_id,
            action=action,
            resource_type="payment_attempt",
            resource_id=attempt.id,
            details={"invoice_id": attempt.invoice_id, "reason": reason} if reason else {"invoice_id": attempt.invoice_id},
            facility_id=attempt.facility_id,
            facility_slug=attempt.facility_slug,
            commit=False,
            raise_on_error=True,
            session=db_session,
        )

    @classmethod
    def enabled(cls) -> bool:
        return os.getenv("FLUTTERWAVE_ENABLED", "false").strip().lower() == "true"

    @staticmethod
    def _money(value: Decimal) -> str:
        return format(value.quantize(Decimal("0.01")), ".2f")

    @classmethod
    async def create_checkout(cls, *, invoice: Invoice, patient, user, facility_slug: str, key: str, payload_hash: str):
        if not cls.enabled():
            raise FlutterwaveError("Hosted payments are not enabled")
        if not invoice.facility_id or invoice.facility_slug != facility_slug:
            raise FlutterwaveError("Invoice not found")
        if not patient.email:
            raise FlutterwaveError("A patient email is required for hosted checkout")
        if invoice.status == "CANCELLED":
            raise FlutterwaveError("Cancelled invoices cannot receive payments")

        existing = db_session.query(PaymentAttempt).filter_by(
            facility_id=invoice.facility_id, idempotency_key=key
        ).first()
        if existing:
            if existing.payload_hash != payload_hash:
                raise FlutterwaveError("Idempotency key was already used for another checkout")
            return existing, False

        active = db_session.query(PaymentAttempt).filter(
            PaymentAttempt.facility_id == invoice.facility_id,
            PaymentAttempt.invoice_id == invoice.id,
            or_(
                PaymentAttempt.status.in_(["CHECKOUT_UNKNOWN", "REVIEW_REQUIRED"]),
                (PaymentAttempt.status.in_(["INITIATING", "PENDING"])) & (PaymentAttempt.expires_at > cls._now()),
            ),
        ).first()
        if active:
            raise FlutterwaveError("A prior online payment attempt is active or needs reconciliation for this invoice")

        paid = db_session.query(func.coalesce(func.sum(Payment.amount), 0)).filter_by(invoice_id=invoice.id).scalar()
        amount = Decimal(str(invoice.total or 0)) - Decimal(str(paid or 0))
        if amount <= 0:
            raise FlutterwaveError("Invoice has no outstanding balance")

        currency = (invoice.currency or "NGN").upper()
        if currency != "NGN":
            raise FlutterwaveError("Hosted checkout currently supports NGN invoices only")
        tx_ref = "HIS-" + secrets.token_urlsafe(24).replace("-", "x").replace("_", "y")
        attempt = PaymentAttempt(
            facility_id=invoice.facility_id,
            facility_slug=facility_slug,
            branch_id=invoice.branch_id,
            invoice_id=invoice.id,
            requested_by_user_id=str(user.id),
            idempotency_key=key,
            payload_hash=payload_hash,
            tx_ref=tx_ref,
            amount=amount,
            currency=currency,
            status="INITIATING",
            expires_at=cls._now() + timedelta(minutes=30),
        )
        db_session.add(attempt)
        db_session.flush()
        cls._audit_attempt(attempt, "FLUTTERWAVE_CHECKOUT_INITIATED")
        db_session.commit()

        secret = os.getenv("FLUTTERWAVE_SECRET_KEY", "")
        app_origin = os.getenv("PUBLIC_APP_ORIGIN", "").strip().rstrip("/")
        if not app_origin.startswith("https://"):
            attempt.status = "FAILED"
            attempt.failure_code = "RETURN_ORIGIN_NOT_CONFIGURED"
            db_session.commit()
            raise FlutterwaveError("Hosted checkout return origin is not configured")

        amount_text = cls._money(amount)
        checksum_source = f"{amount_text}{currency}{patient.email}{tx_ref}{secret}"
        payload_hash_provider = hashlib.sha256(checksum_source.encode("utf-8")).hexdigest()
        payload = {
            "tx_ref": tx_ref,
            "amount": amount_text,
            "currency": currency,
            "redirect_url": f"{app_origin}/payment-return",
            "customer": {"email": patient.email, "name": patient.full_name},
            "customizations": {"title": "HIS.Pro", "description": "Hospital invoice payment"},
            "meta": {"checksum": payload_hash_provider},
        }
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0), trust_env=False, follow_redirects=False) as client:
                response = await client.post(
                    f"{cls.API_BASE}/payments",
                    json=payload,
                    headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
                )
            body = response.json()
            checkout_url = body.get("data", {}).get("link") if isinstance(body, dict) else None
            parsed = urlparse(checkout_url or "")
            if response.status_code >= 300 or body.get("status") != "success" or parsed.scheme != "https" or parsed.hostname != "checkout.flutterwave.com":
                raise FlutterwaveError("Payment provider could not create a secure checkout")
            attempt = db_session.query(PaymentAttempt).filter_by(id=attempt.id).with_for_update().first()
            attempt.checkout_url = checkout_url
            if attempt.status == "INITIATING":
                attempt.status = "PENDING"
            db_session.commit()
            return attempt, True
        except httpx.HTTPError:
            db_session.rollback()
            current = db_session.query(PaymentAttempt).filter_by(id=attempt.id).first()
            if current:
                current.status = "CHECKOUT_UNKNOWN"
                current.failure_code = "PROVIDER_RESPONSE_UNKNOWN"
                cls._audit_attempt(current, "FLUTTERWAVE_CHECKOUT_UNCERTAIN", current.failure_code)
                db_session.commit()
            raise FlutterwaveError("Provider response is uncertain. Do not start another payment; ask billing to review this attempt.")
        except (ValueError, KeyError, TypeError, FlutterwaveError):
            db_session.rollback()
            current = db_session.query(PaymentAttempt).filter_by(id=attempt.id).first()
            if current:
                current.status = "FAILED"
                current.failure_code = "CHECKOUT_INIT_FAILED"
                cls._audit_attempt(current, "FLUTTERWAVE_CHECKOUT_FAILED", current.failure_code)
                db_session.commit()
            raise FlutterwaveError("Payment provider checkout could not be initialized")

    @classmethod
    async def verify_provider_transaction(cls, transaction_id: str) -> dict:
        secret = os.getenv("FLUTTERWAVE_SECRET_KEY", "")
        if not transaction_id.isdigit() or len(transaction_id) > 30:
            raise FlutterwaveError("Invalid provider transaction identifier")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0), trust_env=False, follow_redirects=False) as client:
                response = await client.get(
                    f"{cls.API_BASE}/transactions/{transaction_id}/verify",
                    headers={"Authorization": f"Bearer {secret}"},
                )
            body = response.json()
            if response.status_code != 200 or body.get("status") != "success" or not isinstance(body.get("data"), dict):
                raise FlutterwaveError("Transaction verification failed")
            return body["data"]
        except (httpx.HTTPError, ValueError, TypeError):
            raise FlutterwaveError("Transaction verification is temporarily unavailable")

    @classmethod
    def settle_verified(cls, transaction: dict) -> tuple[PaymentAttempt | None, bool]:
        tx_ref = str(transaction.get("tx_ref") or "")
        attempt = db_session.query(PaymentAttempt).filter_by(tx_ref=tx_ref).with_for_update().first()
        if not attempt:
            return None, False

        provider_tx_id = str(transaction.get("id") or "")
        if attempt.status == "SUCCESSFUL":
            return attempt, False
        if attempt.status not in {"PENDING", "INITIATING", "CHECKOUT_UNKNOWN"} or (
            attempt.status != "CHECKOUT_UNKNOWN" and attempt.expires_at < cls._now()
        ):
            return attempt, False

        if transaction.get("status") in {"failed", "cancelled", "canceled"}:
            attempt.status = "FAILED"
            attempt.failure_code = "PROVIDER_NOT_SUCCESSFUL"
            cls._audit_attempt(attempt, "FLUTTERWAVE_PAYMENT_FAILED", attempt.failure_code)
            db_session.commit()
            return attempt, False

        verified_amount = Decimal(str(transaction.get("amount", "0"))).quantize(Decimal("0.01"))
        if (
            transaction.get("status") != "successful"
            or transaction.get("currency") != attempt.currency
            or verified_amount != Decimal(str(attempt.amount)).quantize(Decimal("0.01"))
            or not provider_tx_id.isdigit()
        ):
            attempt.status = "REVIEW_REQUIRED"
            attempt.failure_code = "VERIFICATION_MISMATCH"
            cls._audit_attempt(attempt, "FLUTTERWAVE_PAYMENT_REVIEW_REQUIRED", attempt.failure_code)
            db_session.commit()
            return attempt, False

        duplicate = db_session.query(Payment).filter_by(provider_transaction_id=provider_tx_id).first()
        if duplicate:
            attempt.status = "REVIEW_REQUIRED"
            attempt.failure_code = "TRANSACTION_ALREADY_APPLIED"
            cls._audit_attempt(attempt, "FLUTTERWAVE_PAYMENT_REVIEW_REQUIRED", attempt.failure_code)
            db_session.commit()
            return attempt, False

        invoice = db_session.query(Invoice).filter_by(
            id=attempt.invoice_id, facility_id=attempt.facility_id, facility_slug=attempt.facility_slug
        ).with_for_update().first()
        if not invoice or invoice.status == "CANCELLED":
            attempt.status = "REVIEW_REQUIRED"
            attempt.failure_code = "INVOICE_UNAVAILABLE"
            cls._audit_attempt(attempt, "FLUTTERWAVE_PAYMENT_REVIEW_REQUIRED", attempt.failure_code)
            db_session.commit()
            return attempt, False
        paid = db_session.query(func.coalesce(func.sum(Payment.amount), 0)).filter_by(invoice_id=invoice.id).scalar()
        balance = Decimal(str(invoice.total or 0)) - Decimal(str(paid or 0))
        if balance != Decimal(str(attempt.amount)):
            attempt.status = "REVIEW_REQUIRED"
            attempt.failure_code = "INVOICE_BALANCE_CHANGED"
            cls._audit_attempt(attempt, "FLUTTERWAVE_PAYMENT_REVIEW_REQUIRED", attempt.failure_code)
            db_session.commit()
            return attempt, False

        payment = Payment(
            invoice_id=invoice.id,
            amount=attempt.amount,
            payment_method="FLUTTERWAVE",
            provider="FLUTTERWAVE",
            provider_transaction_id=provider_tx_id,
            reference_number=attempt.tx_ref,
            notes="Verified provider settlement",
            payment_date=cls._now(),
        )
        db_session.add(payment)
        invoice.status = "PAID"
        invoice.paid_date = cls._now()
        linked_order = db_session.query(LabOrder).filter_by(invoice_id=invoice.id).with_for_update().first()
        if linked_order and linked_order.status == "AWAITING_PAYMENT":
            linked_order.status = "PENDING"
        attempt.status = "SUCCESSFUL"
        attempt.provider_transaction_id = provider_tx_id
        attempt.verified_at = cls._now()
        from app.services.audit_log_service import AuditLogService
        AuditLogService.log_action(
            user_id=attempt.requested_by_user_id,
            action="FLUTTERWAVE_PAYMENT_SETTLED",
            resource_type="payment_attempt",
            resource_id=attempt.id,
            details={"provider": "FLUTTERWAVE", "invoice_id": invoice.id},
            facility_id=attempt.facility_id,
            facility_slug=attempt.facility_slug,
            commit=False,
            raise_on_error=True,
            session=db_session,
        )
        db_session.commit()
        return attempt, True

    @staticmethod
    def verify_webhook_signature(signature: str | None) -> bool:
        expected = os.getenv("FLUTTERWAVE_WEBHOOK_SECRET_HASH", "")
        return bool(signature and expected and hmac.compare_digest(signature, expected))
