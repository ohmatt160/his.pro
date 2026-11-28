import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine

import app.models  # noqa: F401
from app.extensions import Base, db_session
from app.models.facility import Facility
from app.models.patient import Patient
from app.models.radiology import Radiology, RadiologyReportRevision
from app.models.user import User
from app.routes.radiology import (
    RadiologyReport,
    add_radiology_report,
    release_radiology_report,
)


def run_immediate(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Expected the database-only route coroutine to complete synchronously")


class RadiologyReportReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.engine = create_engine(f"sqlite:///{os.path.join(cls.temp_dir.name, 'radiology-review.db')}")
        Base.metadata.create_all(bind=cls.engine)
        cls.original_factory = db_session.session_factory
        db_session.remove()
        db_session.configure(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        db_session.remove()
        db_session.configure(bind=cls.original_factory.kw["bind"])
        cls.engine.dispose()
        cls.temp_dir.cleanup()

    def setUp(self):
        db_session.remove()
        db_session.query(RadiologyReportRevision).delete()
        db_session.query(Radiology).delete()
        db_session.query(Patient).delete()
        db_session.query(User).delete()
        db_session.query(Facility).delete()
        self.facility = Facility(
            id="rad-review-facility", name="Review Clinic", type="hospital",
            slug="review-clinic", canonical_subdomain="review-clinic", is_active=True,
        )
        self.author = User(
            id="rad-review-author", username="rad-author", email="author@review.test",
            password_hash="unused", role="RADIOLOGIST", facility_id=self.facility.id,
            facility_slug=self.facility.slug, is_active=True,
        )
        self.reviewer = User(
            id="rad-review-doctor", username="rad-doctor", email="doctor@review.test",
            password_hash="unused", role="DOCTOR", facility_id=self.facility.id,
            facility_slug=self.facility.slug, is_active=True,
        )
        self.patient = Patient(
            id="rad-review-patient", first_name="Test", last_name="Patient",
            date_of_birth=date(1990, 1, 1), email="patient@review.test",
            facility_id=self.facility.id, facility_slug=self.facility.slug, is_active=True,
        )
        self.order = Radiology(
            id="rad-review-order", patient_id=self.patient.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            modality="X-ray", body_part="Chest", status="ordered",
            requested_by=self.reviewer.id,
        )
        db_session.add_all([self.facility, self.author, self.reviewer, self.patient, self.order])
        db_session.commit()

    def test_report_requires_independent_release_and_preserves_amendment_history(self):
        with patch("app.routes.radiology.AuditLogService.log_action"), \
             patch("app.routes.radiology._publish_radiology_event"), \
             patch("app.routes.radiology.PatientNotificationService.create") as notify, \
             patch("app.routes.radiology.OrderWorkflowService.record"), \
             patch("app.routes.radiology.ClinicalWorkflowService.notify_user"):
            draft = run_immediate(add_radiology_report(
                self.order.id,
                RadiologyReport(report="No acute finding."),
                self.author,
                db_session,
            ))
            self.assertEqual(draft.status, "ordered")
            self.assertEqual(draft.report_status, "DRAFT")
            notify.assert_not_called()

            with self.assertRaises(HTTPException) as same_author:
                run_immediate(release_radiology_report(self.order.id, self.author, db_session))
            self.assertEqual(same_author.exception.status_code, 403)

            released = run_immediate(release_radiology_report(self.order.id, self.reviewer, db_session))
            self.assertEqual(released.status, "completed")
            self.assertEqual(released.report_status, "RELEASED")
            self.assertEqual(released.report_revision_number, 1)
            notify.assert_called_once()

            with self.assertRaises(HTTPException) as missing_reason:
                run_immediate(add_radiology_report(
                    self.order.id,
                    RadiologyReport(report="Amended report."),
                    self.author,
                    db_session,
                ))
            self.assertEqual(missing_reason.exception.status_code, 422)

            amendment = run_immediate(add_radiology_report(
                self.order.id,
                RadiologyReport(
                    report="Amended report.",
                    amendment_reason="Additional image review clarified the interpretation.",
                ),
                self.author,
                db_session,
            ))
            self.assertEqual(amendment.report_status, "DRAFT")
            self.assertEqual(amendment.status, "ordered")
            self.assertEqual(notify.call_count, 1)

            rereleased = run_immediate(release_radiology_report(self.order.id, self.reviewer, db_session))
            self.assertEqual(rereleased.report_revision_number, 2)
            revisions = db_session.query(RadiologyReportRevision).filter_by(order_id=self.order.id).order_by(
                RadiologyReportRevision.revision_number,
            ).all()
            self.assertEqual([row.report for row in revisions], ["No acute finding.", "Amended report."])
            self.assertEqual(
                revisions[1].amendment_reason,
                "Additional image review clarified the interpretation.",
            )
            self.assertEqual(notify.call_count, 2)


if __name__ == "__main__":
    unittest.main()
