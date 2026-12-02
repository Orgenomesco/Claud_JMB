-- 001 · Esquema inicial (SPEC §3.1 y §3.2).
-- Fechas: 'AAAA-MM-DD'. Fechas-hora: ISO 8601 en UTC con milisegundos ('AAAA-MM-DDTHH:MM:SS.sssZ').

CREATE TABLE inbox (
    id       TEXT PRIMARY KEY CHECK (length(id) = 36),
    title    TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 500),
    notes    TEXT CHECK (notes IS NULL OR length(notes) <= 10000),
    status   TEXT CHECK (status IS NULL OR status IN ('to_triage', 'archived')),
    created  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE tasks (
    id            TEXT PRIMARY KEY CHECK (length(id) = 36),
    title         TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 500),
    status        TEXT NOT NULL DEFAULT 'not_started'
                  CHECK (status IN ('not_started', 'doing', 'blocked', 'completed', 'archived')),
    day           TEXT CHECK (day IS NULL OR day IN ('today', 'tomorrow', 'waiting')),
    waiting_since TEXT CHECK (waiting_since IS NULL OR date(waiting_since) IS waiting_since),
    mit_of        TEXT CHECK (mit_of IS NULL OR date(mit_of) IS mit_of),
    due           TEXT CHECK (due IS NULL OR date(due) IS due),
    effort        TEXT CHECK (effort IS NULL OR effort IN ('S', 'M', 'L')),
    delegated_to  TEXT CHECK (delegated_to IS NULL OR length(delegated_to) BETWEEN 1 AND 100),
    follow_up     TEXT CHECK (follow_up IS NULL OR date(follow_up) IS follow_up),
    inbox_source  TEXT REFERENCES inbox (id) ON DELETE RESTRICT,
    created       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    completed_on  TEXT CHECK (completed_on IS NULL OR date(completed_on) IS completed_on),
    postponed     INTEGER NOT NULL DEFAULT 0 CHECK (postponed >= 0),
    last_edited   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

-- Una sola MIT por fecha (las archivadas no cuentan). Respaldo en la base de la regla de §5.
CREATE UNIQUE INDEX tasks_mit_of_unique ON tasks (mit_of)
    WHERE mit_of IS NOT NULL AND status <> 'archived';

CREATE INDEX tasks_day          ON tasks (day);
CREATE INDEX tasks_status       ON tasks (status);
CREATE INDEX tasks_due          ON tasks (due)          WHERE due IS NOT NULL;
CREATE INDEX tasks_follow_up    ON tasks (follow_up)    WHERE follow_up IS NOT NULL;
CREATE INDEX tasks_completed_on ON tasks (completed_on) WHERE completed_on IS NOT NULL;
CREATE INDEX tasks_inbox_source ON tasks (inbox_source) WHERE inbox_source IS NOT NULL;
CREATE INDEX inbox_status       ON inbox (status);

-- last_edited lo pone el almacén en cada cambio, salvo que la propia escritura lo fije.
CREATE TRIGGER tasks_touch_last_edited
AFTER UPDATE ON tasks
FOR EACH ROW WHEN NEW.last_edited IS OLD.last_edited
BEGIN
    UPDATE tasks SET last_edited = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = NEW.id;
END;
