//! Runs bot turns: one at a time per bot, with a timeout, logs, and one retry.
use crate::db::{now, Bot};
use crate::harness::{Event, Turn};
use crate::App;
use serde_json::json;
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};

pub fn system_prompt(app: &App, bot: &Bot) -> String {
    let api = format!("http://{}", app.addr);
    let about = app.db.setting("about_you");
    let about = if about.trim().is_empty() { String::new() } else { format!("\n\nAbout the user (shared by all bots):\n{}", about.trim()) };
    format!(
        "You are {name}, a persistent AI bot in nova-bot, a self-hosted team of bots. Your role: {role}.\n\
         Your bot id is `{id}`. Your working folder is your own and persists between tasks.\n\n\
         Memory: keep durable facts, user preferences and rules in ./MEMORY.md (short bullet lines). \
         Read it at the start of a task when it matters. Append a one-line dated work log entry to it \
         after meaningful work. Never store passwords or keys there.\n\n\
         Other bots: list them with `curl -s {api}/api/bots`. Ask one and wait for its answer with \
         `curl -s -X POST {api}/api/bots/<bot_id>/messages -H 'content-type: application/json' \
         -d '{{\"text\":\"...\",\"from\":\"{id}\",\"wait\":true}}'`. Only delegate when it really helps.\n\n\
         Answer concisely in plain English.{about}",
        name = bot.name, role = bot.role, id = bot.id
    )
}

pub fn emit(app: &App, v: serde_json::Value) {
    let _ = app.events.send(v.to_string());
}

fn set_status(app: &App, bot: &mut Bot, status: &str, last: Option<&str>) {
    bot.status = status.into();
    if let Some(l) = last {
        bot.last = l.chars().take(140).collect();
    }
    bot.updated_at = now();
    app.db.save_bot(bot);
    emit(app, json!({"type": "bot", "bot": bot}));
}

fn say(app: &App, bot_id: &str, kind: &str, text: &str, tool: Option<&str>) {
    let m = app.db.add_message(bot_id, kind, text, tool, None);
    emit(app, json!({"type": "message", "message": m}));
}

/// Run one turn and return the bot's final reply, or the error text.
pub async fn run_turn(app: Arc<App>, bot_id: String, prompt: String) -> Result<String, String> {
    let lock = app.locks.lock().await.entry(bot_id.clone()).or_default().clone();
    let _guard = lock.lock().await; // turns for the same bot queue up here

    let Some(mut bot) = app.db.bot(&bot_id) else { return Err("Bot not found.".into()) };
    set_status(&app, &mut bot, "working", None);

    let mut result = attempt(&app, &mut bot, &prompt).await;
    if result.is_err() && bot.session_id.is_some() {
        // A broken or expired session is the usual cause: start fresh once.
        bot.session_id = None;
        app.db.save_bot(&bot);
        result = attempt(&app, &mut bot, &prompt).await;
    }
    match result {
        Ok(reply) => {
            set_status(&app, &mut bot, "idle", Some(&reply));
            Ok(reply)
        }
        Err(e) => {
            say(&app, &bot.id, "error", &e, None);
            set_status(&app, &mut bot, "error", Some(&e));
            Err(e)
        }
    }
}

async fn attempt(app: &App, bot: &mut Bot, prompt: &str) -> Result<String, String> {
    let Some(h) = app.harnesses.iter().find(|h| h.id() == bot.harness) else {
        return Err(format!("Unknown harness: {}", bot.harness));
    };
    let dir = app.data_dir.join("bots").join(&bot.id);
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let system = system_prompt(app, bot);
    let blocked = crate::apps::blocked_tools(&bot.apps_off);
    let mut cmd = h.command(&Turn {
        prompt, system: &system, model: &bot.model, session: bot.session_id.as_deref(), blocked_tools: &blocked,
    });
    cmd.current_dir(&dir).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true);
    let mut child = cmd.spawn().map_err(|e| format!("Could not start {}: {e}", h.label()))?;

    let mut stdin = child.stdin.take().unwrap();
    stdin.write_all(prompt.as_bytes()).await.map_err(|e| e.to_string())?;
    drop(stdin);
    let mut stderr = child.stderr.take().unwrap();
    let err_task = tokio::spawn(async move {
        let mut s = String::new();
        let _ = stderr.read_to_string(&mut s).await;
        s
    });
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();

    let mut last_text = String::new();
    let mut outcome: Option<Result<String, String>> = None;
    let read = async {
        while let Ok(Some(line)) = lines.next_line().await {
            for ev in h.parse(&line) {
                match ev {
                    Event::Session(s) => {
                        bot.session_id = Some(s);
                        app.db.save_bot(bot);
                    }
                    Event::Text(t) => {
                        say(app, &bot.id, "bot", &t, None);
                        last_text = t;
                    }
                    Event::Tool { name, detail } => say(app, &bot.id, "step", &detail, Some(&name)),
                    Event::Done(r) => {
                        if !r.trim().is_empty() && r.trim() != last_text {
                            say(app, &bot.id, "bot", r.trim(), None);
                            last_text = r.trim().into();
                        }
                        outcome = Some(Ok(last_text.clone()));
                    }
                    Event::Error(e) => outcome = Some(Err(e)),
                }
            }
        }
    };
    if tokio::time::timeout(Duration::from_secs(app.turn_timeout), read).await.is_err() {
        let _ = child.kill().await;
        return Err(format!("Stopped: the turn ran longer than {} minutes.", app.turn_timeout / 60));
    }
    let status = child.wait().await.map_err(|e| e.to_string())?;
    let stderr = err_task.await.unwrap_or_default();
    eprintln!("[{}] turn exit={status} stderr={}", bot.id, stderr.trim());
    outcome.unwrap_or_else(|| {
        let tail: String = stderr.trim().chars().rev().take(400).collect::<Vec<_>>().into_iter().rev().collect();
        Err(if tail.is_empty() { format!("{} exited ({status}) without an answer.", h.label()) } else { tail })
    })
}
