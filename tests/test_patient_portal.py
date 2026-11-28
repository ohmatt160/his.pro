import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from fastapi import BackgroundTasks, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

import app.models  # noqa: F401
from app.extensions import Base, db_session
from app.models.facility import Facility
from app.models.lab import LabOrder, LabResult, LabTest
from app.models.patient import Patient, PatientPortalAccount, PatientPortalInvitation, PatientPortalPasswordReset
from app.models.radiology import Radiology, RadiologyReportRevision
from app.models.user import User
from app.middleware.jwt import create_access_token, utc_now
from app.routes.patient_portal import (
    EnrollmentRequest,
    InvitationIssue,
    LoginRequest,
    PasswordResetRequest,
    PasswordResetConfirm,
    NotificationPreferencesUpdate,
    create_patient_invitation,
    enroll_patient,
    get_patient_account,
    get_patient_results,
    patient_login,
    request_patient_password_reset,
    confirm_patient_password_reset,
    get_patient_notification_preferences,
    update_patient_notification_preferences,
)
from app.services.patient_notification_service import PatientNotificationService


def run_immediate(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Expected this database-only route coroutine to complete synchronously")


class PatientPortalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.engine = create_engine(f"sqlite:///{os.path.join(cls.temp_dir.name, 'patient-portal.db')}")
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
        db_session.query(RadiologyReportRevision).delete()
        db_session.query(Radiology).delete()
        db_session.query(LabResult).delete()
        db_session.query(LabOrder).delete()
        db_session.query(LabTest).delete()
        db_session.query(PatientPortalPasswordReset).delete()
        db_session.query(PatientPortalInvitation).delete()
        db_session.query(PatientPortalAccount).delete()
        db_session.query(Patient).delete()
        db_session.query(User).delete()
        db_session.query(Facility).delete()
        facility = Facility(
            id="portal-facility", name="Portal Test", type="hospital", slug="portal-test",
            canonical_subdomain="portal-test", is_active=True,
        )
        user = User(
            id="portal-admin", username="portal-admin", email="admin@portal.test",
            password_hash="unused", role="ADMIN", facility_id=facility.id,
            facility_slug=facility.slug, is_active=True,
        )
        patient = Patient(
            id="portal-patient", first_name="Patient", last_name="One", date_of_birth=date(1990, 1, 1),
            email="patient@portal.test", phone="+2348012345678", facility_id=facility.id, facility_slug=facility.slug, is_active=True,
        )
        other_patient = Patient(
            id="portal-other-patient", first_name="Patient", last_name="Two", date_of_birth=date(1990, 1, 1),
            email="other@portal.test", facility_id=facility.id, facility_slug=facility.slug, is_active=True,
        )
        db_session.add_all([facility, user, patient, other_patient])
        db_session.commit()
        self.facility, self.user, self.patient, self.other_patient = facility, user, patient, other_patient

    def test_invitation_enrollment_and_released_results_are_patient_scoped(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/v1/patient-portal/invitations/portal-patient", "headers": []})
        invitation = run_immediate(create_patient_invitation(
            self.patient.id, InvitationIssue(identity_verified=True, contact_verified=True),
            request, self.user, db_session,
        ))
        saved_invite = db_session.query(PatientPortalInvitation).one()
        self.assertNotEqual(saved_invite.token_hash, invitation.enrollment_token)

        run_immediate(enroll_patient(EnrollmentRequest(token=invitation.enrollment_token, password="EpicPortal2026"), db_session))
        self.assertEqual(db_session.query(PatientPortalAccount).filter_by(patient_id=self.patient.id).count(), 1)
        with self.assertRaises(HTTPException):
            run_immediate(enroll_patient(EnrollmentRequest(token=invitation.enrollment_token, password="EpicPortal2026"), db_session))

        login = run_immediate(patient_login(LoginRequest(
            facility_slug=self.facility.slug, email=self.patient.email, password="EpicPortal2026",
        ), db_session))
        with patch("app.jwt_blocklist.is_blocklisted", return_value=False):
            account = get_patient_account(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=login.access_token), db_session,
            )
        with self.assertRaises(HTTPException):
            get_patient_account(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=create_access_token(self.user.id)),
                db_session,
            )

        test = LabTest(
            id="portal-test", name="Complete Blood Count", code="CBC",
            facility_id=self.facility.id, facility_slug=self.facility.slug, is_active=True,
        )
        own_order = LabOrder(
            id="portal-own-order", patient_id=self.patient.id, test_id=test.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            status="COMPLETED", order_date=utc_now(),
        )
        other_order = LabOrder(
            id="portal-other-order", patient_id=self.other_patient.id, test_id=test.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            status="COMPLETED", order_date=utc_now(),
        )
        draft_order = LabOrder(
            id="portal-draft-order", patient_id=self.patient.id, test_id=test.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            status="COMPLETED", order_date=utc_now(),
        )
        db_session.add_all([test, own_order, other_order, draft_order])
        db_session.flush()
        db_session.add_all([
            LabResult(id="portal-released", order_id=own_order.id, value="Normal", status="RELEASED", released_at=utc_now()),
            LabResult(id="portal-draft", order_id=draft_order.id, value="Hidden", status="DRAFT"),
            LabResult(id="portal-other-result", order_id=other_order.id, value="Other patient", status="RELEASED", released_at=utc_now()),
        ])
        released_imaging = Radiology(
            id="portal-rad-released", patient_id=self.patient.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            modality="X-ray", body_part="Chest", status="completed", requested_by=self.user.id,
            report="No acute finding.", report_status="RELEASED", report_revision_number=1,
            report_date=utc_now(), report_reviewed_at=utc_now(),
        )
        amendment_in_progress = Radiology(
            id="portal-rad-amending", patient_id=self.patient.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            modality="MRI", body_part="Knee", status="ordered", requested_by=self.user.id,
            report="Unreleased replacement text.", report_status="DRAFT", report_revision_number=1,
        )
        imaging_draft = Radiology(
            id="portal-rad-draft", patient_id=self.patient.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            modality="CT", body_part="Head", status="ordered", requested_by=self.user.id,
            report="Draft only.", report_status="DRAFT", report_revision_number=0,
        )
        other_patient_imaging = Radiology(
            id="portal-rad-other", patient_id=self.other_patient.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            modality="X-ray", body_part="Other", status="completed", requested_by=self.user.id,
            report="Other patient report.", report_status="RELEASED", report_revision_number=1,
            report_date=utc_now(), report_reviewed_at=utc_now(),
        )
        db_session.add_all([released_imaging, amendment_in_progress, imaging_draft, other_patient_imaging])
        db_session.flush()
        db_session.add(RadiologyReportRevision(
            id="portal-rad-prior-revision", order_id=amendment_in_progress.id,
            facility_id=self.facility.id, facility_slug=self.facility.slug,
            revision_number=1, report="Previously released report.", released_at=utc_now(),
        ))
        db_session.commit()

        results = run_immediate(get_patient_results(request, account, db_session))
        lab_results = [result for result in results if result.kind == "LAB"]
        imaging_results = [result for result in results if result.kind == "RADIOLOGY"]
        self.assertEqual([result.id for result in lab_results], ["portal-released"])
        self.assertEqual(lab_results[0].value, "Normal")
        self.assertEqual(
            {result.report for result in imaging_results},
            {"No acute finding.", "Previously released report."},
        )
        self.assertNotIn("Draft only.", {result.report for result in results})
        self.assertNotIn("Unreleased replacement text.", {result.report for result in results})
        self.assertNotIn("Other patient report.", {result.report for result in results})

    def test_patient_password_reset_is_single_use_and_revokes_existing_tokens(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/v1/patient-portal/invitations/portal-patient", "headers": []})
        invitation = run_immediate(create_patient_invitation(
            self.patient.id, InvitationIssue(identity_verified=True, contact_verified=True),
            request, self.user, db_session,
        ))
        run_immediate(enroll_patient(EnrollmentRequest(token=invitation.enrollment_token, password="EpicPortal2026"), db_session))
        login = run_immediate(patient_login(LoginRequest(
            facility_slug=self.facility.slug, email=self.patient.email, password="EpicPortal2026",
        ), db_session))

        with patch.dict(os.environ, {"PUBLIC_APP_ORIGIN": "https://his-pro.test"}), patch("app.routes.patient_portal.EmailService.send_email", return_value=(True, "sent")):
            tasks = BackgroundTasks()
            result = run_immediate(request_patient_password_reset(
                PasswordResetRequest(facility_slug=self.facility.slug, email=self.patient.email),
                tasks, db_session,
            ))
        self.assertIn("If portal access matches", result["message"])
        self.assertEqual(len(tasks.tasks), 1)
        reset_row = db_session.query(PatientPortalPasswordReset).one()
        reset_url = tasks.tasks[0].args[1]
        reset_token = reset_url.split("#reset=", 1)[1]
        self.assertNotEqual(reset_row.token_hash, reset_token)

        confirm_request = Request({"type": "http", "method": "POST", "path": "/api/v1/patient-portal/password-reset/confirm", "headers": []})
        response = run_immediate(confirm_patient_password_reset(
            PasswordResetConfirm(token=reset_token, password="NewEpicPortal2026"), confirm_request, db_session,
        ))
        self.assertIn("password has been reset", response["message"])
        with self.assertRaises(HTTPException):
            get_patient_account(HTTPAuthorizationCredentials(scheme="Bearer", credentials=login.access_token), db_session)
        relogin = run_immediate(patient_login(LoginRequest(
            facility_slug=self.facility.slug, email=self.patient.email, password="NewEpicPortal2026",
        ), db_session))
        self.assertTrue(relogin.access_token)
        with self.assertRaises(HTTPException):
            run_immediate(confirm_patient_password_reset(
                PasswordResetConfirm(token=reset_token, password="AnotherEpicPassword2026"), confirm_request, db_session,
            ))

    def test_email_and_sms_notifications_require_patient_opt_in(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/v1/patient-portal/invitations/portal-patient", "headers": []})
        invitation = run_immediate(create_patient_invitation(
            self.patient.id, InvitationIssue(identity_verified=True, contact_verified=True),
            request, self.user, db_session,
        ))
        run_immediate(enroll_patient(EnrollmentRequest(token=invitation.enrollment_token, password="EpicPortal2026"), db_session))
        login = run_immediate(patient_login(LoginRequest(
            facility_slug=self.facility.slug, email=self.patient.email, password="EpicPortal2026",
        ), db_session))
        account = get_patient_account(HTTPAuthorizationCredentials(scheme="Bearer", credentials=login.access_token), db_session)
        defaults = run_immediate(get_patient_notification_preferences(account))
        self.assertFalse(defaults.email_notifications)
        self.assertFalse(defaults.sms_notifications)

        with patch.object(PatientNotificationService, "_queue_ohmattos_delivery") as queue_delivery:
            suppressed = PatientNotificationService.create(
                facility_slug=self.facility.slug, patient=self.patient,
                notification_type="result_ready", title="Result ready", message="Sign in to view it.",
                channels=["EMAIL", "SMS"],
            )
            self.assertEqual([item.status for item in suppressed], ["SUPPRESSED", "SUPPRESSED"])
            self.assertEqual(queue_delivery.call_count, 0)

            changed = run_immediate(update_patient_notification_preferences(
                NotificationPreferencesUpdate(email_notifications=True, sms_notifications=True),
                Request({"type": "http", "method": "PUT", "path": "/api/v1/patient-portal/preferences", "headers": []}),
                account, db_session,
            ))
            self.assertTrue(changed.email_notifications and changed.sms_notifications)
            enabled = PatientNotificationService.create(
                facility_slug=self.facility.slug, patient=self.patient,
                notification_type="result_ready", title="Result ready", message="Sign in to view it.",
                channels=["EMAIL", "SMS"],
            )
            self.assertEqual([item.status for item in enabled], ["QUEUED", "QUEUED"])
            self.assertEqual(queue_delivery.call_count, 2)


if __name__ == "__main__":
    unittest.main()
