import os
import tempfile
import unittest
from datetime import date

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

import app.models  # noqa: F401
from app.extensions import Base, db_session
from app.models.branch import Branch
from app.models.diagnostic_intake import PublicDiagnosticRequest
from app.models.facility import Facility
from app.models.hospital_listing import HospitalListing
from app.models.lab import LabTest
from app.models.user import User
from app.middleware.rate_limit import PUBLIC_INTAKE_LIMIT, _rule_for_request
from app.security.data_classification import DataClassification, classification_for_export_entity
from app.routes.diagnostic_intake import (
    DiagnosticRequestReview,
    PublicDiagnosticRequestCreate,
    create_public_diagnostic_request,
    list_diagnostic_requests,
    review_diagnostic_request,
)


def run_immediate(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Expected this database-only route coroutine to complete synchronously")


def make_request():
    return Request({"type": "http", "method": "POST", "path": "/api/v1/public/facilities/diagnostics/diagnostic-requests", "headers": []})


def make_rate_request(method: str, path: str):
    return Request({"type": "http", "method": method, "path": path, "query_string": b"", "headers": []})


class PublicDiagnosticIntakeTests(unittest.TestCase):
    def test_public_intake_uses_its_tight_rate_limit(self):
        intake = make_rate_request("POST", "/api/v1/public/facilities/intake-test/diagnostic-requests")
        unrelated = make_rate_request("GET", "/api/v1/public/facilities/intake-test/diagnostic-requests")

        self.assertEqual(_rule_for_request(intake), PUBLIC_INTAKE_LIMIT)
        self.assertEqual(PUBLIC_INTAKE_LIMIT.limit, 5)
        self.assertEqual(PUBLIC_INTAKE_LIMIT.window_seconds, 60)
        self.assertNotEqual(_rule_for_request(unrelated), PUBLIC_INTAKE_LIMIT)

    def test_contact_request_export_classification_is_restricted(self):
        self.assertEqual(
            classification_for_export_entity("public_diagnostic_requests"),
            DataClassification.RESTRICTED,
        )

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.engine = create_engine(f"sqlite:///{os.path.join(cls.temp_dir.name, 'public-intake.db')}")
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
        for model in (PublicDiagnosticRequest, LabTest, HospitalListing, Branch, User, Facility):
            db_session.query(model).delete()
        facility = Facility(
            id="intake-facility", name="Intake Test", type="hospital", slug="intake-test",
            canonical_subdomain="intake-test", is_active=True, deletion_status="ACTIVE",
        )
        listing = HospitalListing(
            id="intake-listing", facility_slug=facility.slug, is_public=True,
            display_name=facility.name, department_profiles={}, photos=[],
        )
        branch_a = Branch(
            id="intake-branch-a", facility_id=facility.id, facility_slug=facility.slug,
            name="North Clinic", slug="north", is_active=True, is_public=True,
        )
        branch_b = Branch(
            id="intake-branch-b", facility_id=facility.id, facility_slug=facility.slug,
            name="South Clinic", slug="south", is_active=True, is_public=True,
        )
        private_branch = Branch(
            id="intake-branch-private", facility_id=facility.id, facility_slug=facility.slug,
            name="Private Wing", slug="private", is_active=True, is_public=False,
        )
        test = LabTest(
            id="intake-test", name="Full Blood Count", code="FBC",
            facility_id=facility.id, facility_slug=facility.slug, price=15000,
            currency="NGN", is_active=True, is_public=True,
        )
        hidden_test = LabTest(
            id="intake-hidden-test", name="Private Test", code="PRIV",
            facility_id=facility.id, facility_slug=facility.slug, price=50000,
            currency="NGN", is_active=True, is_public=False,
        )
        admin = User(
            id="intake-admin", username="intake-admin", email="admin@intake.test",
            password_hash="unused", role="ADMIN", facility_id=facility.id,
            facility_slug=facility.slug, is_active=True,
        )
        branch_admin = User(
            id="intake-branch-admin", username="intake-branch-admin", email="branch@intake.test",
            password_hash="unused", role="BRANCH_ADMIN", facility_id=facility.id,
            facility_slug=facility.slug, branch_id=branch_a.id, is_active=True,
        )
        db_session.add_all([
            facility, listing, branch_a, branch_b, private_branch, test, hidden_test, admin, branch_admin,
        ])
        db_session.commit()
        self.facility, self.admin, self.branch_admin = facility, admin, branch_admin
        self.branch_a, self.branch_b = branch_a, branch_b
        self.test, self.hidden_test = test, hidden_test

    def payload(self, branch_id=None, *, test_id=None, email="patient@example.test"):
        return PublicDiagnosticRequestCreate(
            lab_test_id=test_id or self.test.id,
            branch_id=branch_id,
            full_name="  Test Patient  ",
            email=email,
            phone=None,
            preferred_date=None,
            consent=True,
        )

    def submit(self, data, key):
        return run_immediate(create_public_diagnostic_request(
            self.facility.slug, data, make_request(), key, db_session,
        ))

    def test_public_intake_is_idempotent_snapshots_server_price_and_scopes_review(self):
        with self.assertRaises(HTTPException) as missing_branch:
            self.submit(self.payload(), "public-intake-key-0001")
        self.assertEqual(missing_branch.exception.status_code, 422)

        result = self.submit(self.payload(self.branch_a.id), "public-intake-key-0001")
        replay = self.submit(self.payload(self.branch_a.id), "public-intake-key-0001")
        self.assertEqual(result.message, replay.message)
        self.assertEqual(db_session.query(PublicDiagnosticRequest).count(), 1)
        saved = db_session.query(PublicDiagnosticRequest).one()
        self.assertEqual(float(saved.price_snapshot), 15000)
        self.assertEqual(saved.status, "RECEIVED")
        self.assertEqual(saved.full_name, "Test Patient")

        with self.assertRaises(HTTPException) as mismatch:
            self.submit(self.payload(self.branch_a.id, email="different@example.test"), "public-intake-key-0001")
        self.assertEqual(mismatch.exception.status_code, 409)

        self.submit(self.payload(self.branch_b.id), "public-intake-key-0002")
        branch_a_rows = run_immediate(list_diagnostic_requests(
            request_status=None, page=1, per_page=100,
            current_user=self.branch_admin, db=db_session,
        ))
        self.assertEqual([row.branch_id for row in branch_a_rows.items], [self.branch_a.id])
        self.assertEqual(branch_a_rows.items[0].service_name, "Full Blood Count")
        facility_rows = run_immediate(list_diagnostic_requests(
            request_status=None, page=1, per_page=100,
            current_user=self.admin, db=db_session,
        ))
        branch_b_request = next(row for row in facility_rows.items if row.branch_id == self.branch_b.id)
        with self.assertRaises(HTTPException) as cross_branch:
            run_immediate(review_diagnostic_request(
                branch_b_request.id, DiagnosticRequestReview(status="IN_REVIEW"),
                make_request(), self.branch_admin, db_session,
            ))
        self.assertEqual(cross_branch.exception.status_code, 404)

        transitioned = run_immediate(review_diagnostic_request(
            saved.id, DiagnosticRequestReview(status="IN_REVIEW"),
            make_request(), self.branch_admin, db_session,
        ))
        self.assertEqual(transitioned.status, "IN_REVIEW")

    def test_public_request_rejects_private_service_and_private_branch(self):
        with self.assertRaises(HTTPException) as private_service:
            self.submit(self.payload(self.branch_a.id, test_id=self.hidden_test.id), "public-intake-key-0003")
        self.assertEqual(private_service.exception.status_code, 404)

        with self.assertRaises(HTTPException) as private_branch:
            self.submit(self.payload("intake-branch-private"), "public-intake-key-0004")
        self.assertEqual(private_branch.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
