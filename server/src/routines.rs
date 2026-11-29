//! Routines: send a bot a message on a schedule (daily / every N hours) or when a webhook is called.
use crate::db::{now, Routine};
use crate::{supervisor, App};
use chrono::{Datelike, Duration, Local, NaiveDateTime, NaiveTime, TimeZone};
use serde_json::json;
use std::sync::Arc;

/// Parse "HH:MM".
pub fn parse_time(s: &str) -> Option<NaiveTime> {
    NaiveTime::parse_from_str(s.trim(), "%H:%M").ok()
}

/// Parse "1,3,5" (Mon=1 .. Sun=7). Empty = every day. None if any part is invalid.
pub fn parse_days(s: &str) -> Option<Vec<u32>> {
    s.split(',').map(str::trim).filter(|d| !d.is_empty())
        .map(|d| d.parse().ok().filter(|n| (1..=7).contains(n)))
        .collect()
}

/// First local date-time strictly after `after` at `time` on one of `days` (empty = any day).
pub fn next_daily(after: NaiveDateTime, time: NaiveTime, days: &[u32]) -> Option<NaiveDateTime> {
    (0..=7).map(|i| (after.date() + Duration::days(i)).and_time(time))
        .find(|dt| *dt > after && (days.is_empty() || days.contains(&dt.weekday().number_from_monday())))
}

/// When this routine should next run, after `after_ms`. None = only on demand (webhook / Run now).
pub fn next_run(r: &Routine, after_ms: i64) -> Option<i64> {
    match r.kind.as_str() {
        "interval" if r.every_hours > 0 => Some(after_ms + r.every_hours * 3_600_000),
        "daily" => {
            let after = Local.timestamp_millis_opt(after_ms).single()?.naive_local();
            let at = next_daily(after, parse_time(&r.time)?, &parse_days(&r.days)?)?;
            // earliest(): on a DST change pick the first matching instant; skip times that don't exist.
            Local.from_local_datetime(&at).earliest().map(|t| t.timestamp_millis())
                .or_else(|| Local.from_local_datetime(&(at + Duration::hours(1))).earliest().map(|t| t.timestamp_millis()))
        }
        _ => None,
    }
}

/// Webhook-safe random token (no extra crates: std's RandomState is seeded from the OS).
pub fn new_token() -> String {
    use std::hash::{BuildHasher, Hasher};
    (0..2).map(|i| {
        let mut h = std::collections::hash_map::RandomState::new().build_hasher();
        h.write_u64(now() as u64 ^ i);
        format!("{:016x}", h.finish())
    }).collect()
}

/// Run a routine now: post its prompt to the bot as a message and start a turn.
pub fn fire(app: &Arc<App>, r: &mut Routine, payload: Option<String>) {
    let t = now();
    r.last_run = Some(t);
    r.next_run = next_run(r, t);
    app.db.save_routine(r);
    supervisor::emit(app, json!({"type": "routine", "routine": r}));
    if app.db.bot(&r.bot_id).is_none() {
        return;
    }
    let mut text = r.prompt.clone();
    if let Some(p) = payload.filter(|p| !p.trim().is_empty()) {
        text.push_str(&format!("\n\nWebhook data:\n{}", p.chars().take(10_000).collect::<String>()));
    }
    let m = app.db.add_message(&r.bot_id, "user", &text, None, Some(&format!("routine: {}", r.name)));
    supervisor::emit(app, json!({"type": "message", "message": m}));
    let prompt = format!("Scheduled routine \"{}\" (runs automatically; the user is not watching live):\n\n{text}", r.name);
    tokio::spawn(supervisor::run_turn(app.clone(), r.bot_id.clone(), prompt));
}

/// Checks for due routines every 15 seconds. A routine missed while the PC was off runs once on start.
pub async fn scheduler(app: Arc<App>) {
    loop {
        for mut r in app.db.due_routines(now()) {
            fire(&app, &mut r, None);
        }
        tokio::time::sleep(std::time::Duration::from_secs(15)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::NaiveDate;

    fn at(y: i32, m: u32, d: u32, h: u32, min: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(y, m, d).unwrap().and_hms_opt(h, min, 0).unwrap()
    }

    #[test]
    fn daily_runs_later_today_or_tomorrow() {
        let eight = parse_time("08:00").unwrap();
        // 2026-11-30 is a Monday.
        assert_eq!(next_daily(at(2026, 11, 30, 7, 0), eight, &[]), Some(at(2026, 11, 30, 8, 0)));
        assert_eq!(next_daily(at(2026, 11, 30, 8, 0), eight, &[]), Some(at(2026, 12, 1, 8, 0)));
    }

    #[test]
    fn daily_respects_weekdays() {
        let eight = parse_time("08:00").unwrap();
        // Monday 9:00, weekdays only Mon+Fri -> Friday.
        assert_eq!(next_daily(at(2026, 11, 30, 9, 0), eight, &[1, 5]), Some(at(2026, 12, 4, 8, 0)));
        // Only Monday, already past -> next Monday.
        assert_eq!(next_daily(at(2026, 11, 30, 9, 0), eight, &[1]), Some(at(2026, 12, 7, 8, 0)));
    }

    #[test]
    fn parses_input() {
        assert!(parse_time("25:00").is_none());
        assert_eq!(parse_days(""), Some(vec![]));
        assert_eq!(parse_days("1, 5"), Some(vec![1, 5]));
        assert_eq!(parse_days("0"), None);
        assert_eq!(new_token().len(), 32);
        assert_ne!(new_token(), new_token());
    }

    #[test]
    fn interval_and_webhook() {
        let r = Routine { kind: "interval".into(), every_hours: 2, ..Default::default() };
        assert_eq!(next_run(&r, 1000), Some(1000 + 7_200_000));
        let w = Routine { kind: "webhook".into(), ..Default::default() };
        assert_eq!(next_run(&w, 1000), None);
    }
}
