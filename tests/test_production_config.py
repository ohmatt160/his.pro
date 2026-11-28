import os
import unittest
from unittest.mock import patch

from app.utils.production_config import validate_production_configuration


VALID_PRODUCTION_ENV = {
    "APP_ENV": "production",
    "JWT_SECRET_KEY": "j" * 48,
    "CSRF_SECRET_KEY": "c" * 48,
    "COOKIE_SECURE": "true",
    "ALLOWED_ORIGINS": "https://ohmatt160-his-pro-staging.hf.space",
    "DATABASE_URL": "postgresql+psycopg2://hispro:password@db/hispro",
    "ALLOW_SQLITE_IN_PRODUCTION": "false",
    "REDIS_URL": "rediss://redis.example.test:6380/0",
    "REALTIME_REDIS_REQUIRED": "true",
    "ALLOW_IN_MEMORY_COORDINATION": "false",
    "BACKGROUND_JOBS_INLINE": "false",
    "BACKGROUND_JOB_WORKER_ENABLED": "true",
    "METRICS_PUBLIC": "false",
    "METRICS_TOKEN": "m" * 48,
    "PUBLIC_SIGNUP_ENABLED": "false",
    "ONBOARDING_TOKEN": "o" * 48,
    "PUBLIC_APP_ORIGIN": "https://his-pro.com",
    "MAIL_SERVER": "smtp.example.test",
    "MAIL_USERNAME": "mailer@example.test",
    "MAIL_PASSWORD": "mail-secret",
    "MAIL_DEFAULT_SENDER": "HIS.Pro <mailer@example.test>",
    "MAIL_USE_TLS": "true",
}


class ProductionConfigurationTests(unittest.TestCase):
    def test_valid_hardened_configuration_passes(self):
        with patch.dict(os.environ, VALID_PRODUCTION_ENV, clear=True):
            validate_production_configuration()

    def test_staging_startup_failures_remain_fail_closed(self):
        unsafe = {
            **VALID_PRODUCTION_ENV,
            "CSRF_SECRET_KEY": "change-me",
            "ALLOWED_ORIGINS": "http://localhost:5173",
            "REDIS_URL": "",
            "REALTIME_REDIS_REQUIRED": "false",
            "BACKGROUND_JOB_WORKER_ENABLED": "false",
            "METRICS_TOKEN": "change-me",
            "ONBOARDING_TOKEN": "change-me",
        }

        with patch.dict(os.environ, unsafe, clear=True), self.assertRaises(
            RuntimeError
        ) as caught:
            validate_production_configuration()

        message = str(caught.exception)
        self.assertIn("CSRF_SECRET_KEY", message)
        self.assertIn("ALLOWED_ORIGINS", message)
        self.assertIn("REDIS_URL", message)
        self.assertIn("REALTIME_REDIS_REQUIRED", message)
        self.assertIn("BACKGROUND_JOB_WORKER_ENABLED", message)
        self.assertIn("METRICS_TOKEN", message)
        self.assertIn("ONBOARDING_TOKEN", message)

    def test_flutterwave_requires_real_server_side_secrets_when_enabled(self):
        with patch.dict(os.environ, {**VALID_PRODUCTION_ENV, "FLUTTERWAVE_ENABLED": "true"}, clear=True):
            with self.assertRaises(RuntimeError) as caught:
                validate_production_configuration()
        self.assertIn("FLUTTERWAVE_SECRET_KEY", str(caught.exception))
        self.assertIn("FLUTTERWAVE_WEBHOOK_SECRET_HASH", str(caught.exception))

    def test_flutterwave_is_optional_when_disabled(self):
        with patch.dict(os.environ, {**VALID_PRODUCTION_ENV, "FLUTTERWAVE_ENABLED": "false"}, clear=True):
            validate_production_configuration()

    def test_flutterwave_enabled_requires_https_callback_origins(self):
        configured = {
            **VALID_PRODUCTION_ENV,
            "FLUTTERWAVE_ENABLED": "true",
            "FLUTTERWAVE_SECRET_KEY": "f" * 48,
            "FLUTTERWAVE_WEBHOOK_SECRET_HASH": "w" * 48,
            "PUBLIC_APP_ORIGIN": "http://insecure.example",
            "FLUTTERWAVE_WEBHOOK_URL": "",
        }
        with patch.dict(os.environ, configured, clear=True), self.assertRaises(RuntimeError) as caught:
            validate_production_configuration()
        self.assertIn("PUBLIC_APP_ORIGIN", str(caught.exception))
        self.assertIn("FLUTTERWAVE_WEBHOOK_URL", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
