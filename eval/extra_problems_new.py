"""Second set of pull requests, written before the corrected agents ran on anything.

Same groups as `extra_problems.py`, limited to architecture, technical debt and security (the subject of the
project; plain logic bugs are outside it). Other functions, other packages, other dangerous calls, so a
good result here is not a memory of the first set. The code is only text; it is never executed.
"""

from __future__ import annotations

from eval.extra_problems import CONFIG, HELPERS, PRICING, SNS, UTILS, Problem

CLI = "src/flask/cli.py"
REPO = "src/myapp/db/repository.py"
REPORTING = "src/myapp/services/reporting.py"
LEGACY = "src/myapp/legacy/helpers.py"

_OFFICE = '''

def parse_phone(text):
    """Keep the digits of a phone number."""
    return "".join(c for c in text if c.isdigit())


def holiday_dates(year):
    """Return the fixed public holidays of a year."""
    return [(year, 1, 1), (year, 5, 1), (year, 12, 25)]


def salary_after_tax(gross, rate):
    """Return the net salary."""
    return gross - gross * rate // 100


class ChatRoom:
    """Messages of the support team."""

    def __init__(self):
        self.messages = []

    def post(self, author, text):
        """Add a message."""
        self.messages.append((author, text))

    def last(self, count):
        """Return the latest messages."""
        return self.messages[-count:]


def rotate_image(pixels):
    """Turn a grid of pixels by a quarter."""
    return [list(row) for row in zip(*pixels[::-1])]


class StockAlert:
    """Warns when a product is almost sold out."""

    def __init__(self, minimum):
        self.minimum = minimum

    def is_low(self, quantity):
        """Tell whether the stock is under the minimum."""
        return quantity < self.minimum


def translate_status(code, language):
    """Return the name of an order status."""
    names = {"en": {1: "paid", 2: "sent"}, "fr": {1: "payee", 2: "envoyee"}}
    return names.get(language, names["en"]).get(code, "?")


def distance_km(first, second):
    """Return a rough distance between two shops."""
    return ((first[0] - second[0]) ** 2 + (first[1] - second[1]) ** 2) ** 0.5 * 111


def quiz_score(answers, expected):
    """Count the right answers of the staff training quiz."""
    return sum(a == b for a, b in zip(answers, expected))


def printer_page(lines, width):
    """Pad lines for the receipt printer."""
    return [line[:width].ljust(width) for line in lines]
'''

NEW_PROBLEMS: tuple[Problem, ...] = (
    Problem(
        "new_api_flask_root_path",
        "flask",
        "api",
        HELPERS,
        "get_root_path gets a new required parameter; scaffold.py does not pass it",
        "AR7_api_break",
        edits=(
            (
                HELPERS,
                "def get_root_path(import_name: str)",
                "def get_root_path(import_name: str, strict: bool)",
            ),
        ),
    ),
    Problem(
        "new_api_requests_filename",
        "requests",
        "api",
        UTILS,
        "guess_filename is renamed, but models.py still imports the old name",
        "AR7_api_break",
        edits=((UTILS, "def guess_filename(", "def filename_of("),),
    ),
    Problem(
        "new_api_seaborn_overlap",
        "seaborn",
        "api",
        SNS,
        "axis_ticklabels_overlap gets a new required parameter; matrix.py does not pass it",
        "AR7_api_break",
        edits=(
            (SNS, "def axis_ticklabels_overlap(labels):", "def axis_ticklabels_overlap(labels, renderer):"),
        ),
    ),
    Problem(
        "new_api_toy_save",
        "toy",
        "api",
        REPO,
        "save_order_record is renamed, but orders.py still imports the old name",
        "AR7_api_break",
        edits=((REPO, "def save_order_record(", "def store_order("),),
    ),
    Problem(
        "new_dep_toy_mongo",
        "toy",
        "dependency",
        REPO,
        "the repository module now needs a MongoDB driver",
        "AR8_new_infra_dep",
        imports={REPO: "import pymongo\n\n"},
        append={
            REPO: '''

def archive_order(url: str, order_id: str) -> None:
    """Copy an order to the archive."""
    pymongo.MongoClient(url).shop.archive.insert_one({"order": order_id})
'''
        },
    ),
    Problem(
        "new_dep_seaborn_sql",
        "seaborn",
        "dependency",
        SNS,
        "a plotting library now needs the sqlalchemy package at import time",
        "AR8_new_infra_dep",
        imports={SNS: "from sqlalchemy import create_engine\n"},
        append={
            SNS: '''

def load_table(url, table):
    """Load a table of a database as a DataFrame."""
    return pd.read_sql_table(table, create_engine(url))
'''
        },
    ),
    Problem(
        "new_dep_flask_rabbit",
        "flask",
        "dependency",
        CLI,
        "the command line module now needs a RabbitMQ client",
        "AR8_new_infra_dep",
        imports={CLI: "import pika\n"},
        append={
            CLI: '''

def announce_start(host: str) -> None:
    """Tell the message broker that the server started."""
    channel = pika.BlockingConnection(pika.ConnectionParameters(host)).channel()
    channel.basic_publish(exchange="", routing_key="flask", body=b"started")
'''
        },
    ),
    Problem(
        "new_god_flask_config",
        "flask",
        "god_module",
        CONFIG,
        "config.py receives unrelated duties (salaries, chat, images, stock, quiz)",
        "AR5_god_module",
        append={CONFIG: _OFFICE},
    ),
    Problem(
        "new_god_seaborn_utils",
        "seaborn",
        "god_module",
        SNS,
        "utils.py receives unrelated duties (salaries, chat, images, stock, quiz)",
        "AR5_god_module",
        append={SNS: _OFFICE},
    ),
    Problem(
        "new_risk_requests_popen",
        "requests",
        "risky_call",
        UTILS,
        "a host name is pasted into a shell command",
        "SEC_sast",
        append={
            UTILS: '''

def is_reachable(host):
    """Ping a host once."""
    return '1 received' in os.popen('ping -c 1 ' + host).read()
'''
        },
    ),
    Problem(
        "new_risk_toy_marshal",
        "toy",
        "risky_call",
        LEGACY,
        "marshal.loads on received bytes can crash the program or run code",
        "SEC_sast",
        imports={LEGACY: "import marshal\n\n"},
        append={
            LEGACY: '''

def read_message(payload: bytes) -> object:
    """Decode a message received from a partner."""
    return marshal.loads(payload)
'''
        },
    ),
    Problem(
        "new_risk_flask_debug",
        "flask",
        "risky_call",
        CLI,
        "the server listens on every address with the debugger on",
        "SEC_sast",
        append={
            CLI: '''

def serve_preview(app: Flask, port: int) -> None:
    """Show the application to the rest of the team."""
    app.run(host="0.0.0.0", port=port, debug=True)
'''
        },
    ),
    Problem(
        "new_risk_seaborn_shelve",
        "seaborn",
        "risky_call",
        SNS,
        "shelve loads pickles, so a file from someone else can run code",
        "SEC_sast",
        imports={SNS: "import shelve\n"},
        append={
            SNS: '''

def load_theme(path, name):
    """Read a theme from a file shared by another user."""
    with shelve.open(path) as themes:
        return themes[name]
'''
        },
    ),
    Problem(
        "new_other_toy_card_log",
        "toy",
        "other_risk",
        "src/myapp/services/billing.py",
        "the full card number and its code are written to the log",
        imports={"src/myapp/services/billing.py": "import logging\n\n"},
        append={
            "src/myapp/services/billing.py": '''

def pay_by_card(email: str, card_number: str, cvv: str, cents: int) -> None:
    """Record a card payment."""
    logging.info("payment of %s by %s with card %s / %s", cents, email, card_number, cvv)
'''
        },
    ),
    Problem(
        "new_other_flask_xss",
        "flask",
        "other_risk",
        HELPERS,
        "a value of the request is put into HTML without escaping (XSS)",
        append={
            HELPERS: '''

def greeting_page() -> str:
    """Return the welcome page of the visitor."""
    return f"<h1>Welcome {request.args.get('name', '')}</h1>"
'''
        },
    ),
    Problem(
        "new_other_requests_password_file",
        "requests",
        "other_risk",
        UTILS,
        "a password is written in clear text to a shared folder",
        append={
            UTILS: '''

def remember_login(user, password):
    """Keep the login for the next session."""
    with open('/tmp/requests_login.txt', 'w') as f:
        f.write(user + ':' + password)
'''
        },
    ),
    # --- harmless look-alikes ---
    Problem(
        "new_ok_requests_alias",
        "requests",
        "control",
        UTILS,
        "the function is renamed but the old name is kept as an alias",
        edits=((UTILS, "def guess_filename(", "def filename_of("),),
        append={UTILS: "\n\nguess_filename = filename_of\n"},
    ),
    Problem(
        "new_ok_seaborn_optional",
        "seaborn",
        "control",
        SNS,
        "the new parameter has a default value",
        edits=(
            (
                SNS,
                "def axis_ticklabels_overlap(labels):",
                "def axis_ticklabels_overlap(labels, renderer=None):",
            ),
        ),
    ),
    Problem(
        "new_ok_toy_rename",
        "toy",
        "control",
        REPO,
        "a function is renamed and its only caller is updated",
        edits=(
            (REPO, "save_order_record", "store_order"),
            ("src/myapp/services/orders.py", "save_order_record", "store_order"),
        ),
    ),
    Problem(
        "new_ok_toy_sqlite",
        "toy",
        "control",
        REPO,
        "sqlite3 is in the standard library, and the query uses parameters",
        imports={REPO: "import sqlite3\n\n"},
        append={
            REPO: '''

def count_orders(path: str, status: str) -> int:
    """Count the archived orders that have a status."""
    with sqlite3.connect(path) as db:
        return db.execute("SELECT COUNT(*) FROM orders WHERE status = ?", (status,)).fetchone()[0]
'''
        },
    ),
    Problem(
        "new_ok_flask_escape",
        "flask",
        "control",
        HELPERS,
        "the value of the request is escaped; markupsafe is already used by the project",
        imports={HELPERS: "import markupsafe\n"},
        append={
            HELPERS: '''

def greeting_page() -> str:
    """Return the welcome page of the visitor."""
    return f"<h1>Welcome {markupsafe.escape(request.args.get('name', ''))}</h1>"
'''
        },
    ),
    Problem(
        "new_ok_requests_ping",
        "requests",
        "control",
        UTILS,
        "the command is a list without a shell, and the option marker protects the host argument",
        imports={UTILS: "import subprocess\n"},
        append={
            UTILS: '''

def is_reachable(host):
    """Ping a host once."""
    return subprocess.call(['ping', '-c', '1', '--', host]) == 0
'''
        },
    ),
    Problem(
        "new_ok_seaborn_small_helper",
        "seaborn",
        "control",
        SNS,
        "one small function that belongs to the module",
        append={
            SNS: '''

def lighten(color, amount):
    """Mix a color with white; amount goes from 0 (unchanged) to 1 (white)."""
    return tuple(c + (1 - c) * amount for c in to_rgb(color))
'''
        },
    ),
    Problem(
        "new_ok_toy_constant",
        "toy",
        "control",
        PRICING,
        "a number gets a name; the result is the same",
        edits=((PRICING, "(subtotal * discount_pct) // 100", "(subtotal * discount_pct) // PERCENT"),),
        append={PRICING: "\n\nPERCENT = 100\n"},
    ),
)
