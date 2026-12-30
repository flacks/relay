"""Learning schema and the one-time import from pre-index boards."""

from itertools import batched


def init(c, engine):
    # Track only review decisions observed here. Old guide events also include
    # ordinary steering, retries and copied activity, so never import them.
    c.execute("""CREATE TABLE IF NOT EXISTS review_corrections(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), guide INTEGER NOT NULL REFERENCES events(seq),
        project TEXT NOT NULL, fingerprint BLOB, accepted INTEGER REFERENCES events(seq),
        rule INTEGER REFERENCES lesson_keys(id), checks INTEGER, passed INTEGER)""")
    c.execute("""CREATE INDEX IF NOT EXISTS matching_corrections
        ON review_corrections(project,fingerprint)""")
    c.execute("""CREATE INDEX IF NOT EXISTS corrections_by_rule
        ON review_corrections(rule,accepted DESC)""")
    # A reviewer and a worker can propose the same rule on the same task.
    # Show the operator's wording in that case and count the task only once.
    c.execute("""CREATE VIEW IF NOT EXISTS lesson_evidence AS
        SELECT task,rule,guide suggestion,checks,passed,accepted,1 correction
        FROM review_corrections WHERE rule IS NOT NULL
        UNION ALL
        SELECT task,rule,suggestion,checks,passed,accepted,0 FROM lesson_sources s
        WHERE accepted IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM review_corrections r WHERE r.task=s.task AND r.rule=s.rule)""")
    # This transaction also creates the tables. An interrupted upgrade retries
    # the import without modifying any existing lessons, tasks or events.
    if c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lesson_keys'"
    ).fetchone():
        return
    c.execute("""CREATE TABLE lesson_keys(
        id INTEGER PRIMARY KEY, project TEXT, key TEXT, lesson INTEGER REFERENCES lessons(id),
        current INTEGER DEFAULT 1, UNIQUE(project,key))""")
    c.execute("CREATE UNIQUE INDEX current_rule ON lesson_keys(lesson) WHERE current=1")
    c.execute("""CREATE TABLE lesson_sources(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), run INTEGER REFERENCES git_reviews(run),
        rule INTEGER REFERENCES lesson_keys(id), suggestion INTEGER REFERENCES events(seq),
        checks INTEGER, passed INTEGER, accepted INTEGER REFERENCES events(seq))""")
    c.execute("CREATE INDEX evidence_by_rule ON lesson_sources(rule,accepted DESC)")
    rows = c.execute("SELECT id,project,text FROM lessons ORDER BY id")
    for batch in batched(rows, 128):
        keys = engine("rules", rules=[r["text"] for r in batch])
        c.executemany(
            "INSERT OR IGNORE INTO lesson_keys(project,key,lesson) VALUES(?,?,?)",
            [(r["project"], key, r["id"]) for r, key in zip(batch, keys, strict=True)],
        )
    # Old workers recorded a new suggestion immediately after checks in the
    # same transaction. Don't infer missing duplicates or use inherited events.
    c.execute("""
        WITH latest AS (
            SELECT task, max(CASE WHEN kind='started' THEN seq END) run,
                   max(CASE WHEN kind='fork' THEN seq END) fork,
                   max(CASE WHEN kind='accepted' THEN seq END) accepted
            FROM events WHERE kind IN ('started','fork','accepted') GROUP BY task
        )
        INSERT OR IGNORE INTO lesson_sources
        SELECT t.id,a.run,k.id,s.seq,json_array_length(r.result,'$.tests'),
               (SELECT count(*) FROM json_each(r.result,'$.tests') WHERE json_extract(value,'$.pass')),
               CASE WHEN a.accepted>s.seq THEN a.accepted END
        FROM latest a JOIN tasks t ON t.id=a.task JOIN git_reviews r ON r.run=a.run
        JOIN events h ON h.task=t.id AND h.kind='checks' AND h.seq>a.run
        JOIN events s ON s.seq=h.seq+1 AND s.task=t.id AND s.kind='suggestion' AND s.at=h.at
        JOIN lessons l ON l.task=t.id AND l.text=s.text AND l.project=json_extract(t.data,'$.project')
        JOIN lesson_keys k ON k.lesson=l.id
        WHERE a.run>coalesce(a.fork,0)
          AND (coalesce(json_extract(t.data,'$.parent'),0)=0 OR a.fork IS NOT NULL)
          AND json_extract(r.result,'$.passed')=1
          AND json_extract(r.result,'$.base')=json_extract(t.data,'$.base')
          AND json_extract(r.result,'$.commit')=json_extract(t.data,'$.commit')
          AND ((json_extract(t.data,'$.stage')='Done' AND a.accepted>s.seq)
               OR (json_extract(t.data,'$.stage')='Review' AND coalesce(a.accepted,0)<a.run))
    """)
