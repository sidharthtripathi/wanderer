BEGIN;

ALTER TABLE sessions
    ADD COLUMN user_lat DOUBLE PRECISION,
    ADD COLUMN user_lng DOUBLE PRECISION,
    ADD CONSTRAINT sessions_location_pair CHECK (
        (user_lat IS NULL AND user_lng IS NULL)
        OR (
            user_lat IS NOT NULL AND user_lng IS NOT NULL
            AND user_lat BETWEEN -90 AND 90 AND user_lng BETWEEN -180 AND 180
        )
    );

COMMIT;
