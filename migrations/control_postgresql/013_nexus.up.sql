-- Additive: ERNASA NEXUS 12 ajan yönetim sistemi tabloları.
-- Mevcut hiçbir tabloya ya da satıra dokunmaz. control/nexus/store.py aynı DDL'i SQLite ve PostgreSQL'de
-- IF NOT EXISTS ile çalıştırır (search_path = ernasa_control). Yeniden çalıştırma güvenlidir.
CREATE TABLE IF NOT EXISTS nexus_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at BIGINT NOT NULL,
    updated_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nexus_agent_settings (
    agent TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    killed INTEGER NOT NULL DEFAULT 0 CHECK (killed IN (0,1)),
    autonomy TEXT NOT NULL DEFAULT 'onayli' CHECK (autonomy IN ('tam','onayli','yalniz_rapor')),
    llm_daily_calls INTEGER NOT NULL DEFAULT 0,
    budget_daily_minor BIGINT NOT NULL DEFAULT 0,
    disabled_tools TEXT NOT NULL DEFAULT '[]',
    updated_at BIGINT NOT NULL,
    updated_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nexus_tasks (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'bekliyor'
        CHECK (status IN ('bekliyor','calisiyor','onay_bekliyor','tamamlandi','basarisiz','iptal')),
    priority INTEGER NOT NULL DEFAULT 5,
    created_by TEXT NOT NULL,
    parent_id TEXT,
    idem_key TEXT UNIQUE,
    due_at BIGINT NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_tasks_queue ON nexus_tasks(status, due_at);
CREATE INDEX IF NOT EXISTS nexus_tasks_agent ON nexus_tasks(agent, created_at);
CREATE TABLE IF NOT EXISTS nexus_messages (
    id TEXT PRIMARY KEY,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    task_id TEXT,
    body TEXT NOT NULL,
    stamp BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_messages_stamp ON nexus_messages(stamp);
CREATE TABLE IF NOT EXISTS nexus_approvals (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'bekliyor' CHECK (status IN ('bekliyor','onaylandi','reddedildi','uygulandi','hata')),
    task_id TEXT,
    created_at BIGINT NOT NULL,
    decided_by TEXT NOT NULL DEFAULT '',
    decided_at BIGINT,
    outcome TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS nexus_approvals_status ON nexus_approvals(status, created_at);
CREATE TABLE IF NOT EXISTS nexus_reports (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL,
    day TEXT NOT NULL,
    title TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'bilgi' CHECK (level IN ('bilgi','uyari','kritik')),
    body TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    task_id TEXT,
    stamp BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_reports_agent ON nexus_reports(agent, stamp);
CREATE TABLE IF NOT EXISTS nexus_costs (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('llm','telefon','realtime')),
    provider TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    units TEXT NOT NULL DEFAULT '',
    usd_micros BIGINT NOT NULL DEFAULT 0,
    try_minor BIGINT NOT NULL DEFAULT 0,
    paid INTEGER NOT NULL DEFAULT 1 CHECK (paid IN (0,1)),
    estimated INTEGER NOT NULL DEFAULT 0 CHECK (estimated IN (0,1)),
    ref TEXT NOT NULL DEFAULT '',
    day TEXT NOT NULL,
    month TEXT NOT NULL,
    stamp BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_costs_day ON nexus_costs(day, agent);
CREATE INDEX IF NOT EXISTS nexus_costs_month ON nexus_costs(month);
CREATE TABLE IF NOT EXISTS nexus_leads (
    id TEXT PRIMARY KEY,
    company_key TEXT NOT NULL UNIQUE,
    domain TEXT NOT NULL DEFAULT '',
    legal_name TEXT NOT NULL,
    sector TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    segment TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'C' CHECK (category IN ('A','B','C')),
    score INTEGER NOT NULL DEFAULT 0,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    phone_hash TEXT NOT NULL DEFAULT '',
    phone_source_url TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    hr_role_title TEXT NOT NULL DEFAULT '',
    sales_approach TEXT NOT NULL DEFAULT '',
    suggested_package TEXT NOT NULL DEFAULT '',
    verified_on TEXT NOT NULL DEFAULT '',
    iys_checked INTEGER NOT NULL DEFAULT 0 CHECK (iys_checked IN (0,1)),
    call_status TEXT NOT NULL DEFAULT 'yeni'
        CHECK (call_status IN ('yeni','uygun_degil','onay_bekliyor','onayli','arandi','takipte','demo','temsilcide','ilgilenmiyor','ret')),
    reason TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_call_at BIGINT,
    followup_on TEXT NOT NULL DEFAULT '',
    opportunity_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_leads_status ON nexus_leads(call_status, category);
CREATE INDEX IF NOT EXISTS nexus_leads_domain ON nexus_leads(domain);
CREATE TABLE IF NOT EXISTS nexus_suppressions (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('telefon','alan_adi','firma')),
    value_hash TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    stamp BIGINT NOT NULL,
    UNIQUE (kind, value_hash)
);
CREATE TABLE IF NOT EXISTS nexus_calls (
    id TEXT PRIMARY KEY,
    direction TEXT NOT NULL CHECK (direction IN ('gelen','giden','tarayici')),
    channel TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_call_id TEXT UNIQUE,
    party TEXT NOT NULL CHECK (party IN ('kurucu','musteri','bilinmiyor')),
    lead_id TEXT,
    number_masked TEXT NOT NULL DEFAULT '',
    number_hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'planlandi'
        CHECK (status IN ('planlandi','caliyor','gorusmede','tamamlandi','cevapsiz','basarisiz','reddedildi')),
    started_at BIGINT NOT NULL,
    ended_at BIGINT,
    seconds INTEGER NOT NULL DEFAULT 0,
    cost_try_minor BIGINT NOT NULL DEFAULT 0,
    cost_estimated INTEGER NOT NULL DEFAULT 1,
    outcome TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    session_id TEXT
);
CREATE INDEX IF NOT EXISTS nexus_calls_started ON nexus_calls(started_at);
CREATE TABLE IF NOT EXISTS nexus_sessions (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    party TEXT NOT NULL,
    founder_verified INTEGER NOT NULL DEFAULT 0 CHECK (founder_verified IN (0,1)),
    pin_attempts INTEGER NOT NULL DEFAULT 0,
    lead_id TEXT,
    call_id TEXT,
    state TEXT NOT NULL DEFAULT '{}',
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0,1))
);
CREATE TABLE IF NOT EXISTS nexus_turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    stamp BIGINT NOT NULL,
    UNIQUE (session_id, seq)
);
CREATE TABLE IF NOT EXISTS nexus_memory (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    stamp BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_memory_scope ON nexus_memory(scope, subject, stamp);
CREATE TABLE IF NOT EXISTS nexus_audit (
    id TEXT PRIMARY KEY,
    stamp BIGINT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS nexus_audit_stamp ON nexus_audit(stamp);
-- @postgres-guards (SQLite eşdeğerleri control/nexus/store.py içinde)
CREATE OR REPLACE FUNCTION nexus_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'NEXUS kaydı silinemez veya değiştirilemez (%)', TG_TABLE_NAME;
END;
$$;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'nexus_suppressions_append_only') THEN
        CREATE TRIGGER nexus_suppressions_append_only BEFORE UPDATE OR DELETE ON nexus_suppressions
            FOR EACH ROW EXECUTE FUNCTION nexus_append_only();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'nexus_audit_no_delete') THEN
        CREATE TRIGGER nexus_audit_no_delete BEFORE UPDATE OR DELETE ON nexus_audit
            FOR EACH ROW EXECUTE FUNCTION nexus_append_only();
    END IF;
END;
$$;
