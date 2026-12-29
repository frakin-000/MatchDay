CREATE TABLE IF NOT EXISTS `{{prefix}}/auto_broadcasts` (
    region Utf8 NOT NULL,
    match_id Uint64 NOT NULL,
    provider Utf8,
    url Utf8,
    checked_on Date,
    competition_code Utf8,
    home_team Utf8,
    away_team Utf8,
    kickoff_utc Timestamp,
    verified_at Timestamp,
    PRIMARY KEY (region, match_id)
);
