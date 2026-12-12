// Plain-language titles and one-line stories for the 13 toy branches (tests/fixtures/toy_repo.py).
// Toy layers, top to bottom: interface (api, cli) > application (services) > domain > infrastructure (db, clients).

export const SCENARIO_TEXT = {
  "regress/ar1-cycle": {
    title: "New import cycle",
    story: "services/orders.py starts importing notifications, which already imports orders.",
  },
  "regress/ar2-layer-violation": {
    title: "Upward import from the domain",
    story: "domain/pricing.py imports from the application layer above it.",
  },
  "regress/ar6-bypass": {
    title: "API skips two layers",
    story: "api/routes.py queries the database directly, bypassing services and domain.",
  },
  "regress/ar3-coupling": {
    title: "Coupling jump",
    story: "api/serializers.py gains 10 new internal imports in one change.",
  },
  "regress/ar4-blast-radius": {
    title: "Change to a hub module",
    story: "db/connection.py changes, and most of the package depends on it.",
  },
  "regress/sec-sql-injection": {
    title: "SQL built by concatenation",
    story: "db/repository.py adds a query assembled from user input with string concatenation.",
  },
  "regress/sec-secret": {
    title: "Hard-coded credentials",
    story: "clients/http_client.py hard-codes AWS documentation example keys.",
  },
  "regress/ar5-god-module": {
    title: "God module (deferred type)",
    story: "services/reporting.py gains a large nested function. AR5 is out of the MVP scope.",
  },
  "regress/ar7-api-break": {
    title: "Public API rename (deferred type)",
    story: "domain/pricing.py renames calculate_total without updating callers. AR7 is out of scope.",
  },
  "harmless/docstring": {
    title: "Docstring added",
    story: "services/notifications.py documents notify_order. No import changes.",
  },
  "harmless/reformat": {
    title: "Line wrapped",
    story: "cli/formatters.py wraps one long line. Formatting only.",
  },
  "harmless/rename-local-var": {
    title: "Local variable renamed",
    story: "domain/validation.py renames a variable inside validate_items.",
  },
  "harmless/same-layer-import": {
    title: "Import inside the same layer",
    story: "cli/runner.py imports a formatter from the same interface layer, which is allowed.",
  },
};

export function scenarioText(id) {
  return SCENARIO_TEXT[id] || { title: id, story: "" };
}
