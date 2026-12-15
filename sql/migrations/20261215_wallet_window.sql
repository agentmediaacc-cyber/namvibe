-- The deadline is fixed at reference creation. Reporting payment never restarts it.
ALTER TABLE wallet_topups DROP CONSTRAINT IF EXISTS wallet_topups_check1;
ALTER TABLE wallet_topups ADD CONSTRAINT wallet_topups_check1 CHECK (
  (status='pending' AND reviewed_by IS NULL AND reviewed_at IS NULL AND receipt_hash IS NULL AND transaction_id IS NULL AND reason IS NULL)
  OR (status='approved' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND receipt_hash IS NOT NULL AND transaction_id IS NOT NULL AND reason IS NULL)
  OR (status='rejected' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND receipt_hash IS NULL AND transaction_id IS NULL AND reason IS NOT NULL)
  OR (status='cancelled' AND reviewed_by IS NULL AND reviewed_at IS NOT NULL AND receipt_hash IS NULL AND transaction_id IS NULL AND reason IS NOT NULL)
);
CREATE OR REPLACE FUNCTION expire_wallet_deposits() RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer; m integer;
BEGIN
    UPDATE wallet_requests SET state='cancelled',reviewed_at=created_at+interval '5 minutes'
    WHERE kind='deposit' AND state='issued' AND created_at<=clock_timestamp()-interval '5 minutes';
    GET DIAGNOSTICS n = ROW_COUNT;
    WITH expired AS (
        SELECT t.id,coalesce(r.created_at,t.created_at)+interval '5 minutes' AS deadline
        FROM wallet_topups t LEFT JOIN wallet_requests r ON r.topup_id=t.id
        WHERE t.status='pending' AND coalesce(r.created_at,t.created_at)<=clock_timestamp()-interval '5 minutes'
    )
    UPDATE wallet_topups t SET status='cancelled', reviewed_at=e.deadline,
        reason='No finance confirmation within five minutes. If you sent money, contact support before sending again.'
    FROM expired e WHERE t.id=e.id AND t.status='pending';
    GET DIAGNOSTICS m = ROW_COUNT;
    RETURN n+m;
END $$;

CREATE OR REPLACE FUNCTION enforce_deposit_window() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE started timestamptz;
BEGIN
    IF TG_TABLE_NAME='wallet_topups' THEN
        IF OLD.status<>'pending' AND NEW.status<>OLD.status THEN
            RAISE EXCEPTION 'Closed deposit' USING ERRCODE='NV005';
        END IF;
        SELECT created_at INTO started FROM wallet_requests WHERE topup_id=OLD.id;
        started=coalesce(started,OLD.created_at);
    ELSE
        started=OLD.created_at;
    END IF;
    IF clock_timestamp()>=started+interval '5 minutes' THEN
        RAISE EXCEPTION 'Deposit expired' USING ERRCODE='NV005';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS deposit_window_on_review ON wallet_topups;
CREATE TRIGGER deposit_window_on_review BEFORE UPDATE OF status ON wallet_topups
    FOR EACH ROW WHEN (NEW.status IN ('approved','rejected')) EXECUTE FUNCTION enforce_deposit_window();
DROP TRIGGER IF EXISTS deposit_window_on_report ON wallet_requests;
CREATE TRIGGER deposit_window_on_report BEFORE UPDATE OF state ON wallet_requests
    FOR EACH ROW WHEN (NEW.kind='deposit' AND NEW.state='sent') EXECUTE FUNCTION enforce_deposit_window();
SELECT expire_wallet_deposits();
