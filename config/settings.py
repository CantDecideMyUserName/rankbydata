import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
# deploy, docs and extension
REPO_DIR = BASE_DIR if (BASE_DIR / "deploy").is_dir() else BASE_DIR.parent


def _load_env(path):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


_load_env(BASE_DIR / ".env")


def env(key, default=""):
    return os.environ.get(key, default)


DEBUG = env("DEBUG", "0") == "1"
SECRET_KEY = env("SECRET_KEY") or ("dev-only-insecure-key" if DEBUG else "")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY is required when DEBUG=0")

ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in env("CSRF_TRUSTED_ORIGINS").split(",") if o]
# the app sits under this path
APP_PREFIX = "/" + env("APP_PREFIX").strip("/") if env("APP_PREFIX").strip("/") else ""
FORCE_SCRIPT_NAME = APP_PREFIX or None
LOGIN_URL = "rt:login"
LOGIN_REDIRECT_URL = "rt:sites"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "tracker",
    "tracker.notify",
    "competitors",
    "accounts",
    "aisearch",
    "ask",
    "dash",
    "prepared",
    "teams",
    "reports",
    "hooks",
    "measure",
    "audit",
    "editor",
    "datakeys",
    "indexnow",
    "binglink",
    "bots",
    "uptime",
    "score",
    "moved",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.PrivateMiddleware",
    "tracker.middleware.SiteAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "dash.middleware.NoIndexMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "tracker.context_processors.site_switch",
                "dash.context_processors.look",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

if env("DB_NAME"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME"),
            "USER": env("DB_USER"),
            "PASSWORD": env("DB_PASSWORD"),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"init_command": "PRAGMA journal_mode=WAL;", "timeout": 30},
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = f"{APP_PREFIX}/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
# flag names never change
WHITENOISE_IMMUTABLE_FILE_TEST = r"\.[0-9a-f]{12}\.[a-z0-9.]+$|/dash/flags/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

if not DEBUG:
    # plain http only at an http SITE_URL
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not env("SITE_URL").startswith("http://")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30
SESSION_COOKIE_NAME = "rbd_sessionid"
SESSION_COOKIE_PATH = CSRF_COOKIE_PATH = APP_PREFIX or "/"

# Fernet key for stored credentials; falls back to SECRET_KEY
CREDENTIALS_KEY = env("CREDENTIALS_KEY")
# older search data as files, empty: database
HISTORY_DIR = env("HISTORY_DIR")
HISTORY_MEMORY = env("HISTORY_MEMORY", "400MB")
HISTORY_THREADS = int(env("HISTORY_THREADS", "2"))
GOOGLE_KEY_FILE = env("GOOGLE_KEY_FILE", str(Path.home() / ".config/rank-by-data/google-key.json"))
BING_KEY_FILE = env("BING_KEY_FILE", str(Path.home() / ".config/rank-by-data/bing-key"))
if sys.argv[1:2] == ["test"]:
    # tests never call outside
    GOOGLE_KEY_FILE = BING_KEY_FILE = "/no-key-in-tests"
    COMPETITORS_ICONS = False
    # HISTORY_TESTS=1 runs them on files
    if env("HISTORY_TESTS") == "1":
        TEST_RUNNER = "tracker.history.testing.Runner"
DEEPSEEK_API_KEY = env("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = env("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = env("DEEPSEEK_MODEL", "deepseek-flash")
# competitor triage uses the same AI endpoint
COMPETITORS_TRIAGE_URL = DEEPSEEK_BASE_URL.rstrip("/") + "/chat/completions"
COMPETITORS_TRIAGE_MODEL = DEEPSEEK_MODEL
# server key, per user daily
AI_SETUP_DAILY = int(env("AI_SETUP_DAILY", "20"))
AI_TRIAGE_DAILY = int(env("AI_TRIAGE_DAILY", "40"))

# Ask AI
AI_HOST_NAME = env("AI_HOST_NAME")  # who gets the data
ASK_FREE_QUESTIONS = int(env("ASK_FREE_QUESTIONS", "20"))
ASK_MAX_RUNNING = int(env("ASK_MAX_RUNNING", "2"))
ASK_FAKE = env("ASK_FAKE") == "1"  # needs DEBUG

# Chrome UX Report, one key for everybody
CRUX_API_KEY = env("CRUX_API_KEY")
# users' own SEO tool keys
DATAKEYS_FAKE = env("DATAKEYS_FAKE") == "1"  # needs DEBUG
# tools to switch on
DATAKEYS_CONSENT = [s.strip() for s in env("DATAKEYS_CONSENT").split(",") if s.strip()]

# brand colours: purple or blue
LOOK = env("LOOK", "blue")

PRIVACY_URL = env("PRIVACY_URL")
# "", "nginx" or "cloudflare"
TRUST_PROXY = env("TRUST_PROXY")

# share links, MCP address, email links
SITE_URL = env("SITE_URL").rstrip("/")

# sites at the same time
SYNC_WORKERS = int(env("SYNC_WORKERS", "6"))
# import processes, the rest wait in line
IMPORTS_AT_ONCE = int(env("IMPORTS_AT_ONCE", "3"))
# same, for each other kind of job
JOBS_AT_ONCE = int(env("JOBS_AT_ONCE", "2"))
JOBS_IN_ALL = int(env("JOBS_IN_ALL", "6"))
INDEX_WORKERS = int(env("INDEX_WORKERS", "20"))

# calls per person, all keys
MCP_PER_MINUTE = int(env("MCP_PER_MINUTE", "60"))
MCP_PER_DAY = int(env("MCP_PER_DAY", "10000"))
# web pages allowed on /mcp/
MCP_ORIGINS = [o for o in env("MCP_ORIGINS", "https://chatgpt.com,https://chat.openai.com,https://claude.ai,"
                              "https://claude.com").lower().split(",") if o]
EXPORT_DIR = Path(env("EXPORT_DIR", str(BASE_DIR / "exports")))
# who may call the extension API
EXTENSION_ORIGINS = {f"chrome-extension://{i.strip()}" for i in env("EXTENSION_IDS").split(",") if i.strip()}

EMAIL_HOST = env("EMAIL_HOST")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_SSL = env("EMAIL_USE_SSL", "0") == "1"
EMAIL_USE_TLS = not EMAIL_USE_SSL and env("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 30
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL")
# empty: the address above
REPORTS_FROM_EMAIL = env("REPORTS_FROM_EMAIL")
# client reports, whole server
REPORT_MAILS_A_DAY = int(env("REPORT_MAILS_A_DAY", "1000"))
SERVER_EMAIL = DEFAULT_FROM_EMAIL or "root@localhost"
EMAIL_BACKEND = env("EMAIL_BACKEND") or (
    "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST else "django.core.mail.backends.console.EmailBackend"
)
