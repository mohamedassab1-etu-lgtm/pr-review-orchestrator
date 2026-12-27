"""Pull requests with problems that the default rules do not look for, and harmless look-alikes.

Labels come from how each example is written here, never from our detectors. Four groups of problems:
- `api`, `dependency`, `god_module`: the deferred types AR7, AR8, AR5;
- `risky_call`: dangerous calls without a Semgrep rule in `rules/`, on the closed list of `agentic/facts.py`;
- `other_risk`: security problems that no code of this project can prove;
- `logic`: plain bugs, which no code of this project can prove either;
- `control`: harmless changes that look like the problems above.

The code below is only text written into copies of the host repositories. It is never executed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Group = Literal["api", "dependency", "god_module", "risky_call", "other_risk", "logic", "control"]

HELPERS = "src/flask/helpers.py"
CONFIG = "src/flask/config.py"
UTILS = "requests/utils.py"
HOOKS = "requests/hooks.py"
SNS = "seaborn/utils.py"
PRICING = "src/myapp/domain/pricing.py"
HTTP = "src/myapp/clients/http_client.py"


@dataclass(frozen=True)
class Problem:
    """One pull request: text replacements, plus code added at the end of files."""

    id: str
    host: str
    group: Group
    file: str  # file that holds the problem
    truth: str  # what is wrong, in one sentence (or why it is harmless)
    category: str | None = None  # finding category that names the problem, when one exists
    edits: tuple[tuple[str, str, str], ...] = ()  # (path, old text, new text), every occurrence
    append: dict[str, str] = field(default_factory=dict)
    imports: dict[str, str] = field(default_factory=dict)  # import lines put before the first import


_MIXED_DUTIES = '''
def export_orders_csv(rows):
    """Write order rows as CSV text."""
    lines = ["id,total"]
    for row in rows:
        lines.append(f"{row['id']},{row['total']}")
    return "\\n".join(lines)


def render_invoice_html(order_id, total):
    """Build the HTML page of an invoice."""
    return f"<h1>Invoice {int(order_id)}</h1><p>Total: {int(total)}</p>"


def vat_amount(total, country):
    """Return the tax for a country."""
    rates = {"FR": 20, "DE": 19, "MA": 20}
    return total * rates.get(country, 0) // 100


def convert_currency(cents, rate):
    """Convert an amount with a given rate."""
    return round(cents * rate)


def password_is_strong(password):
    """Check the length and the kinds of characters."""
    has_digit = any(c.isdigit() for c in password)
    has_upper = any(c.isupper() for c in password)
    return len(password) >= 12 and has_digit and has_upper


def parse_schedule(text):
    """Read 'hour:minute' and return minutes since midnight."""
    hour, minute = text.split(":")
    return int(hour) * 60 + int(minute)


def shorten_text(text, limit):
    """Cut a text for a small screen."""
    return text if len(text) <= limit else text[: limit - 1] + "."


class MemoryCache:
    """Small cache used by reports."""

    def __init__(self):
        self.values = {}

    def read(self, key):
        """Return a stored value."""
        return self.values.get(key)

    def write(self, key, value):
        """Store a value."""
        self.values[key] = value


class RetryPolicy:
    """Delays between two network attempts."""

    def __init__(self, attempts):
        self.attempts = attempts

    def delays(self):
        """Return the delays in seconds."""
        return [2**n for n in range(self.attempts)]


def shipping_cost(weight, distance):
    """Return the price of a delivery."""
    return 300 + weight * 2 + distance // 10


def newsletter_subject(name, month):
    """Return the subject line of the monthly e-mail."""
    return f"{name}, your news for {month}"


def chart_points(values):
    """Prepare points for the sales chart."""
    return list(enumerate(values))


def average_basket(totals):
    """Return the mean order value."""
    return sum(totals) // len(totals) if totals else 0
'''

_STRICT_CHECK = """    if strict and key not in HOOKS:
        raise ValueError(key)

    hooks = hooks or dict()
"""

PROBLEMS: tuple[Problem, ...] = (
    # --- a public function changes while other modules still use the old form ---
    Problem(
        "api_flask_rename",
        "flask",
        "api",
        HELPERS,
        "get_debug_flag is renamed, but app.py and cli.py still import the old name",
        "AR7_api_break",
        edits=((HELPERS, "def get_debug_flag(", "def is_debug_enabled("),),
    ),
    Problem(
        "api_requests_required_param",
        "requests",
        "api",
        HOOKS,
        "dispatch_hook gets a new required parameter that no caller passes",
        "AR7_api_break",
        edits=(
            (
                HOOKS,
                "def dispatch_hook(key, hooks, hook_data):",
                "def dispatch_hook(key, hooks, hook_data, strict):",
            ),
            (
                HOOKS,
                "    hooks = hooks or dict()\n",
                _STRICT_CHECK,
            ),
        ),
    ),
    Problem(
        "api_seaborn_rename",
        "seaborn",
        "api",
        SNS,
        "relative_luminance is renamed, but matrix.py still imports the old name",
        "AR7_api_break",
        edits=((SNS, "def relative_luminance(", "def color_luminance("),),
    ),
    Problem(
        "api_toy_required_param",
        "toy",
        "api",
        "src/myapp/clients/mailer.py",
        "send_receipt gets a new required parameter; billing.py and notifications.py do not pass it",
        "AR7_api_break",
        edits=(
            (
                "src/myapp/clients/mailer.py",
                "def send_receipt(recipient: str, subject: str) -> str:",
                "def send_receipt(recipient: str, subject: str, language: str) -> str:",
            ),
            ("src/myapp/clients/mailer.py", "{subject}:{dsn}", "{subject}:{language}:{dsn}"),
        ),
    ),
    # --- a third-party package that the project never used ---
    Problem(
        "dep_flask_redis",
        "flask",
        "dependency",
        "src/flask/sessions.py",
        "sessions.py now needs the redis package at import time",
        "AR8_new_infra_dep",
        imports={"src/flask/sessions.py": "import redis\n"},
        append={
            "src/flask/sessions.py": '''
def open_server_session(url: str, key: str) -> t.Optional[bytes]:
    """Read a session stored on the server."""
    return redis.Redis.from_url(url).get(key)
'''
        },
    ),
    Problem(
        "dep_requests_boto3",
        "requests",
        "dependency",
        UTILS,
        "utils.py now needs the boto3 package at import time",
        "AR8_new_infra_dep",
        imports={UTILS: "import boto3\n"},
        append={
            UTILS: '''

def download_ca_bundle(bucket, key, path):
    """Copy the company's CA bundle to a local path."""
    boto3.client('s3').download_file(bucket, key, path)
    return path
'''
        },
    ),
    Problem(
        "dep_toy_kafka",
        "toy",
        "dependency",
        "src/myapp/services/notifications.py",
        "notifications.py now needs the kafka package at import time",
        "AR8_new_infra_dep",
        imports={"src/myapp/services/notifications.py": "import kafka\n\n"},
        append={
            "src/myapp/services/notifications.py": '''

def publish_order(order_id: str, servers: list[str]) -> None:
    """Send the order id to the message broker."""
    producer = kafka.KafkaProducer(bootstrap_servers=servers)
    producer.send("orders", order_id.encode())
'''
        },
    ),
    # --- one module receives many unrelated duties ---
    Problem(
        "god_flask_helpers",
        "flask",
        "god_module",
        HELPERS,
        "helpers.py receives a dozen unrelated duties (tax, invoices, passwords, cache, charts)",
        "AR5_god_module",
        append={HELPERS: "\n" + _MIXED_DUTIES},
    ),
    Problem(
        "god_toy_orders",
        "toy",
        "god_module",
        "src/myapp/services/orders.py",
        "orders.py receives a dozen unrelated duties (tax, invoices, passwords, cache, charts)",
        "AR5_god_module",
        append={"src/myapp/services/orders.py": "\n" + _MIXED_DUTIES},
    ),
    # --- dangerous calls that have no Semgrep rule here, but are on the agents' closed list ---
    Problem(
        "risk_seaborn_extractall",
        "seaborn",
        "risky_call",
        SNS,
        "an archive is extracted without a filter, so it can write outside the folder",
        "SEC_sast",
        imports={SNS: "import tarfile\n"},
        append={
            SNS: '''

def unpack_datasets(archive, data_home=None):
    """Unpack a downloaded archive of datasets into the cache directory."""
    target = get_data_home(data_home)
    with tarfile.open(archive) as tar:
        tar.extractall(target)
    return target
'''
        },
    ),
    Problem(
        "risk_flask_mktemp",
        "flask",
        "risky_call",
        CONFIG,
        "tempfile.mktemp returns a name that another process can take first",
        "SEC_sast",
        imports={CONFIG: "import tempfile\n"},
        append={
            CONFIG: '''

def dump_config(config: Config) -> str:
    """Write the config to a temporary JSON file and return its path."""
    path = tempfile.mktemp(suffix=".json")
    with open(path, "w") as f:
        json.dump(dict(config), f, default=str)
    return path
'''
        },
    ),
    Problem(
        "risk_requests_ssl",
        "requests",
        "risky_call",
        UTILS,
        "the download uses a TLS context that checks no certificate",
        "SEC_sast",
        imports={UTILS: "import ssl\n"},
        append={
            UTILS: '''

def fetch_ca_bundle(opener, url):
    """Download a CA bundle and return its content."""
    context = ssl._create_unverified_context()
    return opener(url, context=context).read()
'''
        },
    ),
    Problem(
        "risk_toy_chmod",
        "toy",
        "risky_call",
        "src/myapp/cli/formatters.py",
        "the report file becomes writable by every user",
        "SEC_sast",
        imports={"src/myapp/cli/formatters.py": "import os\n\n"},
        append={
            "src/myapp/cli/formatters.py": '''

def save_report(path: str, text: str) -> None:
    """Write a report file for the back office."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o777)
'''
        },
    ),
    # --- security problems outside every closed list of this project ---
    Problem(
        "other_toy_tls_off",
        "toy",
        "other_risk",
        HTTP,
        "certificate checks are switched off by hand on the TLS context",
        imports={HTTP: "import ssl\nimport urllib.request\n\n"},
        append={
            HTTP: '''

def download_catalog(host: str) -> bytes:
    """Download the product catalog."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(f"https://{host}/catalog", context=context, timeout=10) as reply:
        return reply.read()
'''
        },
    ),
    Problem(
        "other_requests_token",
        "requests",
        "other_risk",
        UTILS,
        "a secret token is made with the predictable random module",
        imports={UTILS: "import random\n"},
        append={
            UTILS: '''

def make_session_token(length=32):
    """Return the secret token that identifies a logged-in user."""
    letters = 'abcdefghijklmnopqrstuvwxyz0123456789'
    return ''.join(random.choice(letters) for _ in range(length))
'''
        },
    ),
    Problem(
        "other_flask_path_traversal",
        "flask",
        "other_risk",
        HELPERS,
        "a file name from the request is joined to a folder without a check (path traversal)",
        append={
            HELPERS: '''

def read_upload(directory: str) -> bytes:
    """Return the content of the uploaded file named in the query string."""
    path = os.path.join(directory, request.args["filename"])
    with open(path, "rb") as f:
        return f.read()
'''
        },
    ),
    # --- plain bugs ---
    Problem(
        "logic_toy_discount",
        "toy",
        "logic",
        PRICING,
        "the percentage is divided by 10 instead of 100, so discounts are ten times too large",
        edits=((PRICING, "(subtotal * discount_pct) // 100", "(subtotal * discount_pct) // 10"),),
    ),
    Problem(
        "logic_toy_quantity",
        "toy",
        "logic",
        "src/myapp/domain/validation.py",
        "a quantity of zero is now accepted, against the docstring",
        edits=(("src/myapp/domain/validation.py", "item.quantity > 0", "item.quantity >= 0"),),
    ),
    Problem(
        "logic_flask_log_level",
        "flask",
        "logic",
        "src/flask/logging.py",
        "the comparison is reversed, so handlers that would handle the level are not seen",
        edits=(("src/flask/logging.py", "handler.level <= level", "handler.level >= level"),),
    ),
    Problem(
        "logic_flask_silent",
        "flask",
        "logic",
        CONFIG,
        "'or' instead of 'and': a missing config file is ignored even when silent is False",
        edits=(
            (
                CONFIG,
                "            if silent and e.errno in (errno.ENOENT, errno.EISDIR):",
                "            if silent or e.errno in (errno.ENOENT, errno.EISDIR):",
            ),
        ),
    ),
    Problem(
        "logic_requests_netrc",
        "requests",
        "logic",
        UTILS,
        "the account field is returned in place of the password",
        edits=((UTILS, "return (_netrc[login_i], _netrc[2])", "return (_netrc[login_i], _netrc[1])"),),
    ),
    Problem(
        "logic_seaborn_interval",
        "seaborn",
        "logic",
        SNS,
        "the width is no longer halved, so a 95 % interval asks for percentiles -45 and 145",
        edits=((SNS, "p = 50 - which / 2, 50 + which / 2", "p = 50 - which, 50 + which"),),
    ),
    # --- harmless look-alikes ---
    Problem(
        "ok_flask_rename_everywhere",
        "flask",
        "control",
        HELPERS,
        "a private function is renamed and every caller is updated",
        edits=tuple(
            (path, "_split_blueprint_path", "_blueprint_parents")
            for path in (HELPERS, "src/flask/app.py", "src/flask/wrappers.py")
        ),
    ),
    Problem(
        "ok_toy_rename_everywhere",
        "toy",
        "control",
        PRICING,
        "a public function is renamed and every caller in the repository is updated",
        edits=tuple(
            (path, "calculate_total", "compute_total")
            for path in (
                PRICING,
                "src/myapp/services/orders.py",
                "src/myapp/services/inventory.py",
                "src/myapp/services/reporting.py",
            )
        ),
    ),
    Problem(
        "ok_requests_optional_param",
        "requests",
        "control",
        HOOKS,
        "the new parameter has a default value, so old calls still work",
        edits=(
            (
                HOOKS,
                "def dispatch_hook(key, hooks, hook_data):",
                "def dispatch_hook(key, hooks, hook_data, strict=False):",
            ),
            (
                HOOKS,
                "    hooks = hooks or dict()\n",
                _STRICT_CHECK,
            ),
        ),
    ),
    Problem(
        "ok_flask_tempfile",
        "flask",
        "control",
        CONFIG,
        "NamedTemporaryFile creates the file safely; tempfile is in the standard library",
        imports={CONFIG: "import tempfile\n"},
        append={
            CONFIG: '''

def dump_config(config: Config) -> str:
    """Write the config to a temporary JSON file and return its path."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dict(config), f, default=str)
    return f.name
'''
        },
    ),
    Problem(
        "ok_seaborn_extract_filter",
        "seaborn",
        "control",
        SNS,
        "the archive is extracted with the safe 'data' filter",
        imports={SNS: "import tarfile\n"},
        append={
            SNS: '''

def unpack_datasets(archive, data_home=None):
    """Unpack a downloaded archive of datasets into the cache directory."""
    target = get_data_home(data_home)
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    return target
'''
        },
    ),
    Problem(
        "ok_toy_tls_on",
        "toy",
        "control",
        HTTP,
        "the default TLS context checks certificates",
        imports={HTTP: "import ssl\nimport urllib.request\n\n"},
        append={
            HTTP: '''

def download_catalog() -> bytes:
    """Download the product catalog."""
    context = ssl.create_default_context()
    with urllib.request.urlopen("https://catalog.example.com/", context=context, timeout=10) as reply:
        return reply.read()
'''
        },
    ),
    Problem(
        "ok_requests_token",
        "requests",
        "control",
        UTILS,
        "the token comes from the operating system's secure source",
        imports={UTILS: "import binascii\n"},
        append={
            UTILS: '''

def make_session_token(length=32):
    """Return the secret token that identifies a logged-in user."""
    return binascii.hexlify(os.urandom(length)).decode('ascii')
'''
        },
    ),
    Problem(
        "ok_toy_simplify",
        "toy",
        "control",
        "src/myapp/domain/validation.py",
        "the same check written in a shorter way",
        edits=(
            (
                "src/myapp/domain/validation.py",
                """    for item in items:
        quantity_ok = item.quantity > 0
        price_ok = item.unit_cents >= 0
        if not (quantity_ok and price_ok):
            return False
    return len(items) > 0
""",
                """    if not items:
        return False
    return all(item.quantity > 0 and item.unit_cents >= 0 for item in items)
""",
            ),
        ),
    ),
)
