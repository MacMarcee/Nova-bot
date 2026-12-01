//! Group chats: several bots in one conversation. A message goes to each member in turn
//! (or only to the @mentioned ones). Each sees the chat so far and adds its part, or passes.
use crate::db::{now, Bot, Group};
use crate::{slug, supervisor, ApiResult, App, S};
use axum::{
    extract::{Path, State},
    http::StatusCode,
    Json,
};
use serde_json::{json, Value};
use std::sync::Arc;

/// Group messages live in the messages table under this key.
pub fn key(id: &str) -> String {
    format!("g:{id}")
}

fn emit_group(app: &App, g: &Group) {
    supervisor::emit(app, json!({"type": "group", "group": g}));
}

pub async fn list(State(app): S) -> Json<Vec<Group>> {
    Json(app.db.groups())
}

/// Apply name and members from JSON and check them.
fn apply(app: &App, g: &mut Group, p: &Value) -> Result<(), (StatusCode, String)> {
    let bad = |m: String| Err((StatusCode::BAD_REQUEST, m));
    if let Some(n) = p["name"].as_str() { g.name = n.trim().into(); }
    if let Some(list) = p["members"].as_array() {
        let mut ids: Vec<String> = vec![];
        for v in list {
            let Some(id) = v.as_str() else { return bad("members must be bot ids".into()) };
            if app.db.bot(id).is_none() { return bad(format!("no such bot {id}")); }
            if !ids.iter().any(|x| x == id) { ids.push(id.into()); }
        }
        g.members = ids;
    }
    if g.name.is_empty() { return bad("name is required".into()); }
    if g.members.len() < 2 { return bad("pick at least 2 bots".into()); }
    Ok(())
}

pub async fn create(State(app): S, Json(p): Json<Value>) -> ApiResult<Group> {
    let mut g = Group { id: String::new(), name: String::new(), members: vec![], last: "New group".into(), updated_at: now() };
    apply(&app, &mut g, &p)?;
    g.id = slug(&g.name);
    while app.db.group(&g.id).is_some() {
        g.id = format!("{}-{}", slug(&g.name), now() % 10000);
    }
    app.db.save_group(&g);
    emit_group(&app, &g);
    Ok(Json(g))
}

pub async fn update(State(app): S, Path(id): Path<String>, Json(p): Json<Value>) -> ApiResult<Group> {
    let Some(mut g) = app.db.group(&id) else { return Err((StatusCode::NOT_FOUND, "no such group".into())) };
    apply(&app, &mut g, &p)?;
    app.db.save_group(&g);
    emit_group(&app, &g);
    Ok(Json(g))
}

pub async fn delete(State(app): S, Path(id): Path<String>) -> StatusCode {
    app.db.delete_group(&id);
    supervisor::emit(&app, json!({"type": "group_deleted", "id": id}));
    StatusCode::NO_CONTENT
}

/// A deleted bot leaves every group it was in.
pub fn forget_bot(app: &App, bot_id: &str) {
    for mut g in app.db.groups().into_iter().filter(|g| g.members.iter().any(|m| m == bot_id)) {
        g.members.retain(|m| m != bot_id);
        app.db.save_group(&g);
        emit_group(app, &g);
    }
}

pub async fn messages(State(app): S, Path(id): Path<String>) -> Json<Value> {
    Json(json!(app.db.messages(&key(&id), 300)))
}

pub async fn post(State(app): S, Path(id): Path<String>, Json(p): Json<Value>) -> ApiResult<Value> {
    let Some(g) = app.db.group(&id) else { return Err((StatusCode::NOT_FOUND, "no such group".into())) };
    let text = p["text"].as_str().unwrap_or("").trim().to_string();
    if text.is_empty() {
        return Err((StatusCode::BAD_REQUEST, "text is required".into()));
    }
    let m = say(&app, &g.id, "user", &text, None);
    tokio::spawn(run(app.clone(), g.id, text));
    Ok(Json(json!({"message": m})))
}

fn say(app: &App, group_id: &str, kind: &str, text: &str, sender: Option<&Bot>) -> crate::db::Message {
    let m = app.db.add_message(&key(group_id), kind, text, None, sender.map(|b| b.id.as_str()));
    supervisor::emit(app, json!({"type": "message", "message": m}));
    if let Some(mut g) = app.db.group(group_id) {
        let who = sender.map_or("You", |b| b.name.as_str());
        g.last = format!("{who}: {text}").chars().take(140).collect();
        g.updated_at = now();
        app.db.save_group(&g);
        emit_group(app, &g);
    }
    m
}

/// Who answers: the @mentioned members, or everyone when nobody is mentioned.
fn addressed<'a>(text: &str, members: &'a [Bot]) -> Vec<&'a Bot> {
    let t = text.to_lowercase();
    let named: Vec<&Bot> = members
        .iter()
        .filter(|b| t.contains(&format!("@{}", b.id)) || t.contains(&format!("@{}", b.name.to_lowercase())))
        .collect();
    if named.is_empty() { members.iter().collect() } else { named }
}

fn is_pass(reply: &str) -> bool {
    let r = reply.trim().trim_matches(|c: char| !c.is_alphanumeric());
    r.is_empty() || r.eq_ignore_ascii_case("pass")
}

fn prompt(g: &Group, members: &[Bot], me: &Bot, history: &[crate::db::Message]) -> String {
    let roster: String = members.iter().map(|b| format!("- {} (`{}`): {}\n", b.name, b.id, b.role)).collect();
    let name = |id: &Option<String>| match id {
        Some(id) => members.iter().find(|b| &b.id == id).map_or(id.clone(), |b| b.name.clone()),
        None => "User".into(),
    };
    let chat: String = history
        .iter()
        .filter(|m| m.kind == "user" || m.kind == "bot")
        .map(|m| format!("{}: {}\n\n", name(&m.sender), m.text.chars().take(2000).collect::<String>()))
        .collect();
    format!(
        "You are in the group chat \"{}\" with the user and these bots:\n{roster}\n\
         The chat so far (oldest first):\n\n{chat}---\n\
         It's your turn, {}. Reply to the group with your own part, briefly, and don't repeat what others said. \
         If you have nothing useful to add, reply with just PASS.",
        g.name, me.name
    )
}

/// Members answer one after another, so each sees the replies before it.
async fn run(app: Arc<App>, group_id: String, text: String) {
    let lock = app.locks.lock().await.entry(key(&group_id)).or_default().clone();
    let _guard = lock.lock().await; // messages to the same group queue up here
    let Some(g) = app.db.group(&group_id) else { return };
    let members: Vec<Bot> = g.members.iter().filter_map(|id| app.db.bot(id)).collect();
    for me in addressed(&text, &members) {
        // Keep the bot's own chat readable: show what the group asked.
        let m = app.db.add_message(&me.id, "user", &text, None, Some(&format!("group: {}", g.name)));
        supervisor::emit(&app, json!({"type": "message", "message": m}));
        let history = app.db.messages(&key(&group_id), 40);
        match supervisor::run_turn(app.clone(), me.id.clone(), prompt(&g, &members, me, &history)).await {
            Ok(reply) if is_pass(&reply) => {}
            Ok(reply) => { say(&app, &group_id, "bot", reply.trim(), Some(me)); }
            Err(e) => { say(&app, &group_id, "error", &format!("{}: {e}", me.name), Some(me)); }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bot(id: &str, name: &str) -> Bot {
        Bot {
            id: id.into(), name: name.into(), role: "r".into(), color: String::new(), shape: String::new(),
            harness: String::new(), model: String::new(), status: String::new(), last: String::new(),
            updated_at: 0, session_id: None, apps_off: vec![],
        }
    }

    #[test]
    fn picks_who_answers() {
        let bs = [bot("solver", "Solver"), bot("moodle-watcher", "moodle watcher"), bot("checker", "Checker")];
        let ids = |t: &str| addressed(t, &bs).iter().map(|b| b.id.clone()).collect::<Vec<_>>();
        assert_eq!(ids("what's next?"), ["solver", "moodle-watcher", "checker"]);
        assert_eq!(ids("@Checker look at this"), ["checker"]);
        assert_eq!(ids("@moodle watcher and @solver"), ["solver", "moodle-watcher"]);
        assert_eq!(ids("@moodle-watcher hi"), ["moodle-watcher"]);
    }

    #[test]
    fn detects_pass() {
        assert!(is_pass("PASS"));
        assert!(is_pass(" pass. "));
        assert!(!is_pass("I'll pass this to the planner"));
    }
}
