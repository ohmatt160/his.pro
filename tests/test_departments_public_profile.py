import os
import sys
import tempfile
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tests.test_app_factory import import_isolated_app


class DepartmentsPublicProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.database_path = os.path.join(cls.temp_dir.name, "departments-test.db")
        os.environ["DATABASE_URL"] = f"sqlite:///{cls.database_path}"
        os.environ["RATE_LIMIT_NAMESPACE"] = f"departments-test-{os.path.basename(cls.temp_dir.name)}"

        app, Base, db_session, engine, httpx = import_isolated_app()
        Base.metadata.create_all(bind=engine)
        cls.app = app
        cls.db_session = db_session
        cls.engine = engine
        cls.httpx = httpx

    @classmethod
    def tearDownClass(cls):
        cls.db_session.remove()
        cls.engine.dispose()
        cls.temp_dir.cleanup()

    def test_departments_public_profile_and_referrals(self):
        async def run_test():
            transport = self.httpx.ASGITransport(app=self.app)
            async with self.httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                auth = await client.post("/api/v1/auth/ensure", json={
                    "username": "buth-admin",
                    "email": "admin@buth.example.com",
                    "password": "ButhAdmin2026",
                    "role": "ADMIN",
                    "first_name": "Facility",
                    "last_name": "Admin",
                })
                self.assertEqual(auth.status_code, 200, auth.text)
                headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}

                facility = await client.post("/api/v1/facilities/ensure", json={
                    "name": "BUTH Medical Campus",
                    "type": "hospital",
                    "country": "Nigeria",
                    "modules": ["reception", "records", "consultations", "lab", "pharmacy", "reports"],
                }, headers=headers)
                self.assertEqual(facility.status_code, 200, facility.text)
                self.assertEqual(facility.json()["hospital_type"], "single")
                self.assertEqual(facility.json()["departments"], [])

                settings = await client.put(
                    "/api/v1/facilities/buth-medical-campus/settings",
                    json={"hospital_type": "multi_clinic"},
                    headers=headers,
                )
                self.assertEqual(settings.status_code, 200, settings.text)
                self.assertEqual(settings.json()["hospital_type"], "multi_clinic")

                general = await client.post(
                    "/api/v1/facilities/buth-medical-campus/departments",
                    json={"name": "General Clinic", "location": "Main Building", "services": ["Reception", "Consultation"]},
                    headers=headers,
                )
                eye = await client.post(
                    "/api/v1/facilities/buth-medical-campus/departments",
                    json={"name": "Eye Clinic", "location": "East Wing", "services": ["Consultation"]},
                    headers=headers,
                )
                self.assertEqual(general.status_code, 201, general.text)
                self.assertEqual(eye.status_code, 201, eye.text)
                general_id = general.json()["id"]
                eye_id = eye.json()["id"]

                staff = await client.post(
                    "/api/v1/facilities/buth-medical-campus/staff",
                    json={
                        "fullName": "Dr Eye One",
                        "role": "doctor",
                        "department": "Eye Clinic",
                        "departmentId": eye_id,
                        "departmentIds": [eye_id],
                        "email": "eye.doctor@buth.example.com",
                        "password": "DoctorPass2026",
                    },
                    headers=headers,
                )
                self.assertEqual(staff.status_code, 201, staff.text)
                self.assertEqual(staff.json()["departmentId"], eye_id)

                blocked_delete = await client.delete(
                    f"/api/v1/facilities/buth-medical-campus/departments/{eye_id}",
                    headers=headers,
                )
                self.assertEqual(blocked_delete.status_code, 400, blocked_delete.text)

                profile = await client.put(
                    "/api/v1/facilities/buth-medical-campus/public-profile",
                    json={
                        "is_public": True,
                        "display_name": "BUTH Medical Campus",
                        "description": "Multi-clinic care campus.",
                        "phone": "+2348000000000",
                        "email": "frontdesk@buth.example.com",
                        "photos": [],
                        "departments": [
                            {
                                "id": general_id,
                                "is_visible": True,
                                "services": [{"name": "General Consultation", "price": 5000}],
                                "staff_ids": [],
                                "working_hours": {},
                                "photos": [],
                            }
                        ],
                    },
                    headers=headers,
                )
                self.assertEqual(profile.status_code, 200, profile.text)
                visible_general = next(d for d in profile.json()["departments"] if d["id"] == general_id)
                self.assertTrue(visible_general["is_visible"])
                self.assertEqual(visible_general["services"][0]["name"], "General Consultation")

                published_test = await client.post(
                    "/api/v1/laboratory/tests",
                    json={
                        "name": "Full Blood Count",
                        "code": "FBC-PUBLIC",
                        "price": 8000,
                        "reference_range": "Sensitive clinical detail",
                        "is_public": True,
                        "preparation_instructions": "No special preparation",
                        "turnaround_hours": 24,
                    },
                    headers=headers,
                )
                self.assertEqual(published_test.status_code, 201, published_test.text)
                private_test = await client.post(
                    "/api/v1/laboratory/tests",
                    json={"name": "Private Assay", "code": "PRIVATE-ASSAY", "price": 1000},
                    headers=headers,
                )
                self.assertEqual(private_test.status_code, 201, private_test.text)

                public_listing = await client.get("/api/v1/public/facilities/buth-medical-campus")
                self.assertEqual(public_listing.status_code, 200, public_listing.text)
                public_data = public_listing.json()
                self.assertEqual(len(public_data["diagnostic_services"]), 1)
                self.assertEqual(public_data["diagnostic_services"][0]["name"], "Full Blood Count")
                self.assertNotIn("reference_range", public_data["diagnostic_services"][0])
                self.assertNotIn("staff_ids", public_data["departments"][0])

                private_listing = await client.get("/api/v1/public/facilities/unknown-facility")
                self.assertEqual(private_listing.status_code, 404)

                patient = await client.post(
                    "/api/v1/patients",
                    json={
                        "first_name": "Matt",
                        "last_name": "Whingan",
                        "date_of_birth": "1990-01-01",
                        "gender": "MALE",
                        "department_id": general_id,
                        "medical_history": {},
                    },
                    headers={
                        **headers,
                        "Idempotency-Key": "test:department:patient",
                    },
                )
                self.assertEqual(patient.status_code, 201, patient.text)
                self.assertEqual(patient.json()["department_id"], general_id)

                lab_order_payload = {
                    "patient_id": patient.json()["id"],
                    "test_id": published_test.json()["id"],
                    "priority": "ROUTINE",
                }
                lab_order_headers = {
                    **headers,
                    "Idempotency-Key": "test:department:lab-order-price-snapshot",
                }
                lab_order = await client.post(
                    "/api/v1/laboratory/orders",
                    json=lab_order_payload,
                    headers=lab_order_headers,
                )
                self.assertEqual(lab_order.status_code, 201, lab_order.text)
                self.assertEqual(lab_order.json()["price_snapshot"], 8000)
                self.assertEqual(lab_order.json()["currency_snapshot"], "NGN")
                self.assertEqual(lab_order.json()["status"], "AWAITING_PAYMENT")
                self.assertTrue(lab_order.json()["invoice_id"])

                unpaid_collection = await client.put(
                    f"/api/v1/laboratory/orders/{lab_order.json()['id']}",
                    json={"status": "COLLECTED"},
                    headers=headers,
                )
                self.assertEqual(unpaid_collection.status_code, 409, unpaid_collection.text)

                invoice = await client.get(
                    f"/api/v1/billing/invoices/{lab_order.json()['invoice_id']}",
                    headers=headers,
                )
                self.assertEqual(invoice.status_code, 200, invoice.text)
                self.assertEqual(invoice.json()["amount"], 8000)
                self.assertEqual(invoice.json()["status"], "PENDING")

                updated_test = await client.put(
                    f"/api/v1/laboratory/tests/{published_test.json()['id']}",
                    json={
                        "name": "Full Blood Count",
                        "code": "FBC-PUBLIC",
                        "price": 9500,
                        "is_public": True,
                    },
                    headers=headers,
                )
                self.assertEqual(updated_test.status_code, 200, updated_test.text)
                self.assertEqual(updated_test.json()["price"], 9500)

                replayed_lab_order = await client.post(
                    "/api/v1/laboratory/orders",
                    json=lab_order_payload,
                    headers=lab_order_headers,
                )
                self.assertEqual(replayed_lab_order.status_code, 200, replayed_lab_order.text)
                self.assertEqual(replayed_lab_order.json()["id"], lab_order.json()["id"])
                self.assertEqual(replayed_lab_order.json()["price_snapshot"], 8000)

                payment = await client.post(
                    f"/api/v1/billing/invoices/{lab_order.json()['invoice_id']}/payments",
                    json={"amount": 8000, "payment_method": "CASH"},
                    headers={**headers, "Idempotency-Key": "test:diagnostic:payment-01"},
                )
                self.assertEqual(payment.status_code, 201, payment.text)
                released_order = await client.get(
                    f"/api/v1/laboratory/orders/{lab_order.json()['id']}",
                    headers=headers,
                )
                self.assertEqual(released_order.json()["status"], "PENDING")

                immutable_invoice = await client.put(
                    f"/api/v1/billing/invoices/{lab_order.json()['invoice_id']}",
                    json={"status": "CANCELLED"},
                    headers=headers,
                )
                self.assertEqual(immutable_invoice.status_code, 409, immutable_invoice.text)

                referral = await client.post(
                    "/api/v1/referrals",
                    json={
                        "patient_id": patient.json()["id"],
                        "to_department_id": eye_id,
                        "reason": "Blurred vision",
                        "priority": "urgent",
                    },
                    headers={
                        **headers,
                        "Idempotency-Key": "test:department:referral",
                    },
                )
                self.assertEqual(referral.status_code, 201, referral.text)
                self.assertEqual(referral.json()["to_department_id"], eye_id)

                referral_replay = await client.post(
                    "/api/v1/referrals",
                    json={
                        "patient_id": patient.json()["id"],
                        "to_department_id": eye_id,
                        "reason": "Blurred vision",
                        "priority": "urgent",
                    },
                    headers={
                        **headers,
                        "Idempotency-Key": "test:department:referral",
                    },
                )
                self.assertEqual(referral_replay.status_code, 200, referral_replay.text)
                self.assertEqual(referral_replay.json()["id"], referral.json()["id"])

                accepted = await client.put(
                    f"/api/v1/referrals/{referral.json()['id']}/accept",
                    headers=headers,
                )
                self.assertEqual(accepted.status_code, 200, accepted.text)
                self.assertEqual(accepted.json()["status"], "accepted")

                eye_patients = await client.get(
                    f"/api/v1/patients?department_id={eye_id}",
                    headers=headers,
                )
                self.assertEqual(eye_patients.status_code, 200, eye_patients.text)
                self.assertEqual(eye_patients.json()["total"], 1)
                self.assertEqual(eye_patients.json()["patients"][0]["department_id"], eye_id)

        import asyncio
        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
