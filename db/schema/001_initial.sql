CREATE TABLE IF NOT EXISTS `{{prefix}}/matches` (
    match_id Uint64 NOT NULL,
    season_id Uint64,
    competition_code Utf8,
    matchday Int64,
    status Utf8,
    home_team Utf8,
    away_team Utf8,
    kickoff_utc Timestamp,
    home_score Int64,
    away_score Int64,
    score_duration Utf8,
    home_penalties Int64,
    away_penalties Int64,
    INDEX by_kickoff GLOBAL SYNC ON (kickoff_utc, match_id) COVER (competition_code, season_id, matchday, status, home_team, away_team),
    PRIMARY KEY (match_id)
);
CREATE TABLE IF NOT EXISTS `{{prefix}}/sync_state` (
    league Utf8 NOT NULL,
    last_success_at Timestamp,
    last_attempt_at Timestamp,
    state Utf8,
    received Uint64,
    changed Uint64,
    error Utf8,
    PRIMARY KEY (league)
);
CREATE TABLE IF NOT EXISTS `{{prefix}}/match_broadcasts` (
    region Utf8 NOT NULL,
    match_id Uint64 NOT NULL,
    provider Utf8,
    url Utf8,
    checked_on Date,
    PRIMARY KEY (region, match_id)
);
CREATE TABLE IF NOT EXISTS `{{prefix}}/league_guides` (
    region Utf8 NOT NULL,
    league Utf8 NOT NULL,
    valid_from Date NOT NULL,
    valid_to Date,
    provider Utf8,
    url Utf8,
    source_url Utf8,
    checked_on Date,
    PRIMARY KEY (region, league, valid_from)
);
