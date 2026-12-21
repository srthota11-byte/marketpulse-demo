"""SQLite schema additions for the local operational workflow."""

OPERATIONS_SCHEMA = (
    """CREATE TABLE security_metadata (
        provider TEXT NOT NULL, symbol TEXT NOT NULL, security_id TEXT NOT NULL,
        observed_at TEXT NOT NULL, valid_from TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(provider,symbol,security_id,observed_at,valid_from)
    )""",
    """CREATE TABLE action_evidence (
        provider TEXT NOT NULL, provider_id TEXT NOT NULL, security_id TEXT NOT NULL,
        acquired_at TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(provider,provider_id,security_id,acquired_at)
    )""",
    "CREATE TABLE universes (id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE dataset_manifests (id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE research_protocols (id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE research_results (id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE watchlists (name TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE prospective_studies (id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    """CREATE TABLE study_journal (
        sequence INTEGER PRIMARY KEY, study_id TEXT NOT NULL REFERENCES prospective_studies(id),
        occurred_at TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL
    )""",
    """CREATE INDEX study_entries ON study_journal(study_id,sequence)""",
    """CREATE TABLE monitor_control (
        id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL,
        heartbeat TEXT NOT NULL, stop_requested INTEGER NOT NULL CHECK(stop_requested IN (0,1))
    )""",
    """CREATE TABLE notification_history (
        id TEXT PRIMARY KEY, event_id TEXT NOT NULL, severity INTEGER NOT NULL,
        symbol TEXT NOT NULL, available_at TEXT NOT NULL,
        status TEXT NOT NULL, payload TEXT NOT NULL
    )""",
    """CREATE INDEX notification_symbol ON notification_history(symbol,available_at)""",
)

TERMINAL_SCHEMA = (
    """CREATE TABLE inbox_read (
        notification_id TEXT PRIMARY KEY REFERENCES notification_history(id) ON DELETE CASCADE,
        read_at TEXT NOT NULL
    )""",
    """CREATE TABLE terminal_selection (
        id INTEGER PRIMARY KEY CHECK(id=1),
        watchlist TEXT NOT NULL REFERENCES watchlists(name) ON UPDATE CASCADE ON DELETE CASCADE
    )""",
)

DISCOVERY_SCHEMA = (
    "CREATE TABLE operational_alert_rule (id INTEGER PRIMARY KEY CHECK(id=1), "
    "payload TEXT NOT NULL)",
    """CREATE TABLE notification_frontend_receipt (
        notification_id TEXT PRIMARY KEY REFERENCES notification_history(id) ON DELETE CASCADE,
        acknowledged_at TEXT NOT NULL
    )""",
)
