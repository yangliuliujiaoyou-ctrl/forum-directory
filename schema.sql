-- Dedicated PUBLIC metadata export; never point the renderer at the business DB.
PRAGMA user_version=1;
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
-- Required metadata keys: schema_version=1, scope=all_public_topics,
-- canonical_origin=https://forum.example.invalid, snapshot_at=UTC ISO8601,
-- source_revision=opaque non-secret identifier.
CREATE TABLE public_topics (
  tid INTEGER PRIMARY KEY CHECK(tid>0),
  author_id INTEGER NOT NULL CHECK(author_id>=0),
  nickname TEXT NOT NULL,
  cid INTEGER NOT NULL CHECK(cid>0),
  category_name TEXT NOT NULL,
  channel TEXT NOT NULL CHECK(channel IN ('channel-a','channel-b','other')),
  title TEXT NOT NULL,
  issue TEXT NOT NULL DEFAULT '',
  published_at TEXT NOT NULL,
  updated_at TEXT,
  canonical_path TEXT NOT NULL,
  public INTEGER NOT NULL CHECK(public=1),
  http_status INTEGER NOT NULL CHECK(http_status=200),
  CHECK((cid=1 AND channel='channel-a') OR (cid=2 AND channel='channel-b') OR (cid NOT IN (1,2) AND channel='other'))
);
CREATE INDEX public_topics_history ON public_topics(cid,author_id,published_at,tid);
CREATE INDEX public_topics_groups ON public_topics(channel,author_id,cid);
-- Optional event feed: real source event times only, no titles/private payloads.
CREATE TABLE removed_topics (tid INTEGER PRIMARY KEY, changed_at TEXT NOT NULL);
