import os
import tempfile

# Set before the app is imported. TEST_DATABASE_URL points the same tests at Postgres.
_dir = tempfile.mkdtemp()
os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_dir}/test.db".replace("\\", "/")),
    SESSION_SECRET="test-session", AUDIT_SECRET="test-audit", DEMO_PASSWORD="test-password", SEED_SAMPLES="false",
    COOKIE_SECURE="false", GEMINI_API_KEY="", NOTIFY_WEBHOOK_URL="")
