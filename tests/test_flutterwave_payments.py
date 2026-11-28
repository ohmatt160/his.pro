import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.extensions import Base, db_session
from app.models.audit_log import AuditLog
from app.models.billing import Invoice, Payment, PaymentAttempt
from app.models.facility import Facility
from app.models.patient import Patient
from app.models.user import User
from app.services.flutterwave_service import FlutterwaveService
from app.services.billing_service import BillingService, BillingValidationError


class FlutterwaveSettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.engine = create_engine(f"sqlite:///{os.path.join(cls.temp_dir.name, 'payments.db')}")
        Base.metadata.create_all(bind=cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine)
        cls.original_session_factory = db_session.session_factory
        db_session.remove()
        db_session.configure(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        db_session.remove()
        db_session.configure(bind=cls.original_session_factory.kw["bind"])
        cls.engine.dispose()
        cls.temp_dir.cleanup()

    def setUp(self):
        db_session.query(AuditLog).delete()
        db_session.query(PaymentAttempt).delete()
        db_session.query(Payment).delete()
        db_session.query(Invoice).delete()
        db_session.query(Patient).delete()
        db_session.query(User).delete()
        db_session.query(Facility).delete()
        facility = Facility(
            id="facility-epic", name="Epic Test", type="hospital", slug="epic-test",
            canonical_subdomain="epic-test", is_active=True,
        )
        db_session.add(facility)
        user = User(
            id="user-epic", username="epic-admin", email="epic@example.test",
            password_hash="not-used", role="ADMIN", facility_id=facility.id,
            facility_slug=facility.slug,
        )
        db_session.add(user)
        patient = Patient(
            id="patient-epic", first_name="Test", last_name="Patient",
            date_of_birth=datetime(1990, 1, 1).date(), facility_id=facility.id,
            facility_slug=facility.slug,
        )
        db_session.add(patient)
        invoice = Invoice(
            id="invoice-epic", patient_id=patient.id, invoice_number="INV-EPIC-1",
            facility_id=facility.id, facility_slug=facility.slug, status="PENDING",
            total=Decimal("100.00"), currency="NGN", invoice_date=datetime.now(UTC).replace(tzinfo=None),
        )
        db_session.add(invoice)
        attempt = PaymentAttempt(
            id="attempt-epic", facility_id=facility.id, facility_slug=facility.slug,
            invoice_id=invoice.id, requested_by_user_id=user.id,
            idempotency_key="epic-payment-attempt-key", payload_hash="a" * 64,
            tx_ref="HIS-testtransactionreference123456789", amount=Decimal("100.00"),
            currency="NGN", status="PENDING", expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=5),
        )
        db_session.add(attempt)
        db_session.commit()

    def test_exact_verified_settlement_is_atomic_and_webhook_replay_is_idempotent(self):
        verified = {
            "id": 781245,
            "tx_ref": "HIS-testtransactionreference123456789",
            "status": "successful",
            "currency": "NGN",
            "amount": "100.00",
        }
        attempt, settled = FlutterwaveService.settle_verified(verified)
        self.assertTrue(settled)
        self.assertEqual(attempt.status, "SUCCESSFUL")
        self.assertEqual(db_session.query(Payment).filter_by(provider_transaction_id="781245").count(), 1)
        self.assertEqual(db_session.query(AuditLog).filter_by(action="FLUTTERWAVE_PAYMENT_SETTLED").count(), 1)
        self.assertEqual(db_session.query(Invoice).filter_by(id="invoice-epic").one().status, "PAID")
        replay_attempt, replay_settled = FlutterwaveService.settle_verified(verified)
        self.assertFalse(replay_settled)
        self.assertEqual(replay_attempt.status, "SUCCESSFUL")
        self.assertEqual(db_session.query(Payment).filter_by(provider_transaction_id="781245").count(), 1)
        self.assertEqual(db_session.query(AuditLog).filter_by(action="FLUTTERWAVE_PAYMENT_SETTLED").count(), 1)

    def test_confirmed_callback_can_reconcile_an_uncertain_checkout(self):
        attempt = db_session.query(PaymentAttempt).filter_by(id="attempt-epic").one()
        attempt.status = "CHECKOUT_UNKNOWN"
        db_session.commit()
        attempt, settled = FlutterwaveService.settle_verified({
            "id": 781248,
            "tx_ref": "HIS-testtransactionreference123456789",
            "status": "successful",
            "currency": "NGN",
            "amount": "100.00",
        })
        self.assertTrue(settled)
        self.assertEqual(attempt.status, "SUCCESSFUL")

    def test_manual_payment_is_blocked_while_provider_result_is_unresolved(self):
        attempt = db_session.query(PaymentAttempt).filter_by(id="attempt-epic").one()
        attempt.status = "CHECKOUT_UNKNOWN"
        db_session.commit()
        with self.assertRaisesRegex(BillingValidationError, "needs reconciliation"):
            BillingService.create_payment(
                "invoice-epic",
                {"amount": "100.00", "payment_method": "CASH"},
                facility_slug="epic-test",
            )
        self.assertEqual(db_session.query(Payment).count(), 0)

    def test_amount_mismatch_never_marks_invoice_paid(self):
        attempt, settled = FlutterwaveService.settle_verified({
            "id": 781246,
            "tx_ref": "HIS-testtransactionreference123456789",
            "status": "successful",
            "currency": "NGN",
            "amount": "99.00",
        })
        self.assertFalse(settled)
        self.assertEqual(attempt.status, "REVIEW_REQUIRED")
        self.assertEqual(db_session.query(Payment).count(), 0)
        self.assertEqual(db_session.query(Invoice).filter_by(id="invoice-epic").one().status, "PENDING")

    def test_provider_failure_closes_attempt_without_settling_invoice(self):
        attempt, settled = FlutterwaveService.settle_verified({
            "id": 781247,
            "tx_ref": "HIS-testtransactionreference123456789",
            "status": "failed",
            "currency": "NGN",
            "amount": "100.00",
        })
        self.assertFalse(settled)
        self.assertEqual(attempt.status, "FAILED")
        self.assertEqual(db_session.query(Payment).count(), 0)
        self.assertEqual(db_session.query(Invoice).filter_by(id="invoice-epic").one().status, "PENDING")

    def test_webhook_hash_uses_constant_time_comparison_contract(self):
        with patch.dict(os.environ, {"FLUTTERWAVE_WEBHOOK_SECRET_HASH": "x" * 48}, clear=False):
            self.assertTrue(FlutterwaveService.verify_webhook_signature("x" * 48))
            self.assertFalse(FlutterwaveService.verify_webhook_signature("wrong"))


if __name__ == "__main__":
    unittest.main()
