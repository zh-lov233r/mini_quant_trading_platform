SET LOCAL search_path = public;

CREATE TABLE IF NOT EXISTS event_risk_events (
	id VARCHAR(64) NOT NULL, 
	instrument_id BIGINT NOT NULL, 
	event_type VARCHAR(32) NOT NULL, 
	current_revision INTEGER NOT NULL, 
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_event_risk_type CHECK (event_type IN ('clinical_result','regulatory_decision')), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
);

CREATE INDEX IF NOT EXISTS ix_event_risk_events_instrument_id ON event_risk_events (instrument_id);

CREATE TABLE IF NOT EXISTS event_risk_revisions (
	id VARCHAR(64) NOT NULL, 
	event_id VARCHAR(64) NOT NULL, 
	revision INTEGER NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	earliest_date DATE NOT NULL, 
	latest_date DATE NOT NULL, 
	date_precision VARCHAR(16) NOT NULL, 
	lifecycle VARCHAR(16) NOT NULL, 
	actual_date DATE, 
	source_url TEXT NOT NULL, 
	source_authority VARCHAR(16) NOT NULL, 
	source_published_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	source_excerpt TEXT NOT NULL, 
	source_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	reviewed_at TIMESTAMP WITH TIME ZONE, 
	review_reason TEXT, 
	withdrawn_at TIMESTAMP WITH TIME ZONE, 
	withdrawal_reason TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_event_risk_revision UNIQUE (event_id, revision), 
	CONSTRAINT ck_event_risk_revision_positive CHECK (revision > 0), 
	CONSTRAINT ck_event_risk_date_range CHECK (latest_date >= earliest_date), 
	CONSTRAINT ck_event_risk_precision CHECK (date_precision IN ('day','month','quarter')), 
	CONSTRAINT ck_event_risk_lifecycle CHECK (lifecycle IN ('expected','resolved','cancelled')), 
	CONSTRAINT ck_event_risk_actual_date CHECK ((lifecycle = 'resolved') = (actual_date IS NOT NULL)), 
	CONSTRAINT ck_event_risk_status CHECK (status IN ('pending_review','approved','rejected','withdrawn')), 
	FOREIGN KEY(event_id) REFERENCES event_risk_events (id)
);

CREATE INDEX IF NOT EXISTS ix_event_risk_revisions_event_id ON event_risk_revisions (event_id);

CREATE TABLE IF NOT EXISTS event_risk_coverage (
	id VARCHAR(64) NOT NULL, 
	instrument_id BIGINT NOT NULL, 
	date_start DATE NOT NULL, 
	date_end DATE NOT NULL, 
	sources JSONB NOT NULL, 
	note TEXT NOT NULL, 
	source_sha256 VARCHAR(64) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	reviewed_at TIMESTAMP WITH TIME ZONE, 
	review_reason TEXT, 
	withdrawn_at TIMESTAMP WITH TIME ZONE, 
	withdrawal_reason TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_event_risk_coverage_range CHECK (date_end >= date_start), 
	CONSTRAINT ck_event_risk_coverage_status CHECK (status IN ('pending_review','approved','rejected','withdrawn')), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
);

CREATE INDEX IF NOT EXISTS ix_event_risk_coverage_instrument_id ON event_risk_coverage (instrument_id);

CREATE TABLE IF NOT EXISTS event_risk_operations (
	id VARCHAR(64) NOT NULL, 
	request_hash VARCHAR(64) NOT NULL, 
	operation VARCHAR(100) NOT NULL, 
	arguments JSONB NOT NULL, 
	result JSONB NOT NULL, 
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);

CREATE OR REPLACE FUNCTION public.protect_event_risk_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'event risk evidence cannot be deleted';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['status','review_reason','reviewed_at','withdrawn_at','withdrawal_reason'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['status','review_reason','reviewed_at','withdrawn_at','withdrawal_reason']) THEN
        RAISE EXCEPTION 'event risk evidence content is immutable';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS event_risk_revision_immutable ON public.event_risk_revisions;
CREATE TRIGGER event_risk_revision_immutable BEFORE UPDATE OR DELETE ON public.event_risk_revisions
    FOR EACH ROW EXECUTE FUNCTION public.protect_event_risk_evidence();
DROP TRIGGER IF EXISTS event_risk_coverage_immutable ON public.event_risk_coverage;
CREATE TRIGGER event_risk_coverage_immutable BEFORE UPDATE OR DELETE ON public.event_risk_coverage
    FOR EACH ROW EXECUTE FUNCTION public.protect_event_risk_evidence();
