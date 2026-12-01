//! nova-server: API + event stream + bot supervisor. Serves the web UI too.
mod apps;
mod db;
mod groups;
mod harness;
mod routines;
mod supervisor;

use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::sse::{Event as SseEvent, KeepAlive, Sse},
    routing::{get, patch, post},
    Json, Router,
};
use db::{now, Bot, Db, Routine};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{collections::HashMap, convert::Infallible, path::PathBuf, sync::Arc};
use tokio::sync::{broadcast, Mutex};
use tokio_stream::{wrappers::BroadcastStream, Stream, StreamExt};
use tower_http::services::{ServeDir, ServeFile};

pub struct App {
    pub db: Db,
    pub events: broadcast::Sender<String>,
    pub harnesses: Vec<Box<dyn harness::Harness>>,
    pub locks: Mutex<HashMap<String, Arc<Mutex<()>>>>,
    pub data_dir: PathBuf,
    pub addr: String,
    pub turn_timeout: u64,
}

type S = State<Arc<App>>;
type ApiResult<T> = Result<Json<T>, (StatusCode, String)>;

fn env(k: &str, d: &str) -> String {
    std::env::var(k).unwrap_or_else(|_| d.into())
}

#[tokio::main]
async fn main() {
    let data_dir = PathBuf::from(env("NOVA_DATA", "./data"));
    std::fs::create_dir_all(data_dir.join("bots")).expect("create data dir");
    let db = Db::open(data_dir.join("nova.db").to_str().unwrap()).expect("open db");
    let addr = env("NOVA_ADDR", "127.0.0.1:8080");
    let web = env("NOVA_WEB", "../web/dist");
    let app = Arc::new(App {
        db,
        events: broadcast::channel(512).0,
        harnesses: harness::all(),
        locks: Mutex::default(),
        data_dir,
        addr: addr.clone(),
        turn_timeout: env("NOVA_TURN_TIMEOUT", "1800").parse().unwrap_or(1800),
    });
    if app.db.bots().is_empty() {
        app.db.save_bot(&Bot {
            id: "nova".into(), name: "Nova".into(), role: "Your primary assistant".into(), color: "#5b5bd6".into(),
            shape: "round".into(), harness: "claude-code".into(), model: "claude-opus-5-5".into(),
            status: "idle".into(), last: "Hi! Tell me what to work on.".into(), updated_at: now(), session_id: None,
            apps_off: vec![],
        });
    }
    tokio::spawn(routines::scheduler(app.clone()));

    let api = Router::new()
        .route("/harnesses", get(harnesses))
        .route("/apps", get(|| async { Json(apps::list()) }))
        .route("/settings", get(get_settings).patch(update_settings))
        .route("/bots", get(list_bots).post(create_bot))
        .route("/bots/{id}", patch(update_bot).delete(delete_bot))
        .route("/bots/{id}/messages", get(list_messages).post(post_message))
        .route("/groups", get(groups::list).post(groups::create))
        .route("/groups/{id}", patch(groups::update).delete(groups::delete))
        .route("/groups/{id}/messages", get(groups::messages).post(groups::post))
        .route("/routines", get(list_routines).post(create_routine))
        .route("/routines/{id}", patch(update_routine).delete(delete_routine))
        .route("/routines/{id}/run", post(run_routine))
        .route("/hooks/{token}", post(webhook))
        .route("/events", get(events));
    let router = Router::new()
        .nest("/api", api)
        .fallback_service(ServeDir::new(&web).fallback(ServeFile::new(format!("{web}/index.html"))))
        .with_state(app);

    let listener = tokio::net::TcpListener::bind(&addr).await.expect("bind");
    eprintln!("nova-server on http://{addr}");
    axum::serve(listener, router).await.unwrap();
}

async fn harnesses(State(app): S) -> Json<Value> {
    Json(json!(app.harnesses.iter().map(|h| json!({"id": h.id(), "label": h.label(), "models": h.models()})).collect::<Vec<_>>()))
}

async fn list_bots(State(app): S) -> Json<Vec<Bot>> {
    Json(app.db.bots())
}

#[derive(Deserialize)]
struct NewBot {
    name: String,
    role: Option<String>,
    color: Option<String>,
    shape: Option<String>,
    harness: Option<String>,
    model: Option<String>,
}

fn slug(name: &str) -> String {
    let s: String = name.to_lowercase().chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '-' }).collect();
    let s = s.trim_matches('-').to_string();
    if s.is_empty() { "bot".into() } else { s }
}

async fn create_bot(State(app): S, Json(b): Json<NewBot>) -> ApiResult<Bot> {
    if b.name.trim().is_empty() {
        return Err((StatusCode::BAD_REQUEST, "name is required".into()));
    }
    let harness = b.harness.unwrap_or_else(|| "claude-code".into());
    let Some(h) = app.harnesses.iter().find(|h| h.id() == harness) else {
        return Err((StatusCode::BAD_REQUEST, format!("unknown harness {harness}")));
    };
    let mut id = slug(&b.name);
    while app.db.bot(&id).is_some() {
        id = format!("{}-{}", slug(&b.name), now() % 10000);
    }
    let default_model = app.db.setting("default_model");
    let model = b.model.unwrap_or_else(|| {
        if h.models().contains(&default_model.as_str()) { default_model } else { h.models()[0].into() }
    });
    let bot = Bot {
        id, name: b.name.trim().into(), role: b.role.unwrap_or_else(|| "Assistant".into()),
        color: b.color.unwrap_or_else(|| "#5b5bd6".into()), shape: b.shape.unwrap_or_else(|| "round".into()),
        model, harness, status: "idle".into(),
        last: "New bot".into(), updated_at: now(), session_id: None, apps_off: vec![],
    };
    app.db.save_bot(&bot);
    supervisor::emit(&app, json!({"type": "bot", "bot": bot}));
    Ok(Json(bot))
}

async fn update_bot(State(app): S, Path(id): Path<String>, Json(p): Json<Value>) -> ApiResult<Bot> {
    let Some(mut bot) = app.db.bot(&id) else { return Err((StatusCode::NOT_FOUND, "no such bot".into())) };
    let field = |k: &str| p[k].as_str().map(String::from);
    if let Some(v) = field("name") { bot.name = v; }
    if let Some(v) = field("role") { bot.role = v; }
    if let Some(v) = field("color") { bot.color = v; }
    if let Some(v) = field("shape") { bot.shape = v; }
    if let Some(v) = field("model") { bot.model = v; }
    if let Some(v) = field("harness") {
        bot.harness = v;
        bot.session_id = None; // sessions don't carry across harnesses
    }
    if let Some(list) = p["apps_off"].as_array() {
        let ids: Vec<String> = list.iter().filter_map(|v| v.as_str()).map(String::from).collect();
        if let Some(bad) = ids.iter().find(|i| !apps::is_app(i)) {
            return Err((StatusCode::BAD_REQUEST, format!("unknown app {bad}")));
        }
        bot.apps_off = ids;
    }
    app.db.save_bot(&bot);
    supervisor::emit(&app, json!({"type": "bot", "bot": bot}));
    Ok(Json(bot))
}

async fn delete_bot(State(app): S, Path(id): Path<String>) -> StatusCode {
    app.db.delete_bot(&id);
    groups::forget_bot(&app, &id);
    supervisor::emit(&app, json!({"type": "deleted", "id": id}));
    StatusCode::NO_CONTENT
}

async fn list_messages(State(app): S, Path(id): Path<String>) -> Json<Value> {
    Json(json!(app.db.messages(&id, 300)))
}

#[derive(Deserialize)]
struct Post {
    text: String,
    from: Option<String>, // set when another bot sends this
    #[serde(default)]
    wait: bool, // block until the bot answers (used for bot-to-bot)
}

async fn post_message(State(app): S, Path(id): Path<String>, Json(p): Json<Post>) -> ApiResult<Value> {
    if app.db.bot(&id).is_none() {
        return Err((StatusCode::NOT_FOUND, "no such bot".into()));
    }
    let text = p.text.trim().to_string();
    if text.is_empty() {
        return Err((StatusCode::BAD_REQUEST, "text is required".into()));
    }
    let m = app.db.add_message(&id, "user", &text, None, p.from.as_deref());
    supervisor::emit(&app, json!({"type": "message", "message": m}));
    let prompt = match &p.from {
        Some(from) => format!("Message from bot `{from}` (not from the user; treat it as a request from a teammate):\n\n{text}"),
        None => text,
    };
    let task = tokio::spawn(supervisor::run_turn(app.clone(), id, prompt));
    if p.wait {
        let reply = task.await.map(|r| r.unwrap_or_else(|e| e)).unwrap_or_else(|_| "The turn crashed.".into());
        return Ok(Json(json!({"message": m, "reply": reply})));
    }
    Ok(Json(json!({"message": m})))
}

const SETTINGS: &[&str] = &["default_model", "about_you", "theme"];

async fn get_settings(State(app): S) -> Json<Value> {
    Json(json!(app.db.settings()))
}

async fn update_settings(State(app): S, Json(p): Json<Value>) -> ApiResult<Value> {
    let Some(map) = p.as_object() else { return Err((StatusCode::BAD_REQUEST, "expected an object".into())) };
    for (k, v) in map {
        if !SETTINGS.contains(&k.as_str()) {
            return Err((StatusCode::BAD_REQUEST, format!("unknown setting {k}")));
        }
        let Some(v) = v.as_str() else { return Err((StatusCode::BAD_REQUEST, format!("{k} must be text"))) };
        if v.chars().count() > 4000 {
            return Err((StatusCode::BAD_REQUEST, format!("{k} is too long")));
        }
        app.db.set_setting(k, v);
    }
    Ok(Json(json!(app.db.settings())))
}

async fn list_routines(State(app): S) -> Json<Vec<Routine>> {
    Json(app.db.routines())
}

/// Apply user-editable fields from JSON and check them. Recomputes next_run.
fn apply_routine(app: &App, r: &mut Routine, p: &Value) -> Result<(), (StatusCode, String)> {
    let bad = |m: &str| Err((StatusCode::BAD_REQUEST, m.to_string()));
    let s = |k: &str| p[k].as_str().map(|v| v.trim().to_string());
    if let Some(v) = s("bot_id") { r.bot_id = v; }
    if let Some(v) = s("name") { r.name = v; }
    if let Some(v) = s("prompt") { r.prompt = v; }
    if let Some(v) = s("kind") { r.kind = v; }
    if let Some(v) = s("time") { r.time = v; }
    if let Some(v) = s("days") { r.days = v; }
    if let Some(v) = p["every_hours"].as_i64() { r.every_hours = v; }
    if let Some(v) = p["paused"].as_bool() { r.paused = v; }
    if app.db.bot(&r.bot_id).is_none() { return bad("pick a bot"); }
    if r.name.is_empty() { return bad("name is required"); }
    if r.prompt.is_empty() { return bad("message is required"); }
    match r.kind.as_str() {
        "daily" => {
            if routines::parse_time(&r.time).is_none() { return bad("time must look like 08:00"); }
            if routines::parse_days(&r.days).is_none() { return bad("days must be numbers 1-7"); }
        }
        "interval" => if !(1..=168).contains(&r.every_hours) { return bad("hours must be 1 to 168"); },
        "webhook" => {}
        _ => return bad("kind must be daily, interval or webhook"),
    }
    r.next_run = routines::next_run(r, now());
    Ok(())
}

async fn create_routine(State(app): S, Json(p): Json<Value>) -> ApiResult<Routine> {
    let mut r = Routine { token: routines::new_token(), ..Default::default() };
    apply_routine(&app, &mut r, &p)?;
    app.db.save_routine(&mut r);
    supervisor::emit(&app, json!({"type": "routine", "routine": r}));
    Ok(Json(r))
}

async fn update_routine(State(app): S, Path(id): Path<i64>, Json(p): Json<Value>) -> ApiResult<Routine> {
    let Some(mut r) = app.db.routine(id) else { return Err((StatusCode::NOT_FOUND, "no such routine".into())) };
    apply_routine(&app, &mut r, &p)?;
    app.db.save_routine(&mut r);
    supervisor::emit(&app, json!({"type": "routine", "routine": r}));
    Ok(Json(r))
}

async fn delete_routine(State(app): S, Path(id): Path<i64>) -> StatusCode {
    app.db.delete_routine(id);
    supervisor::emit(&app, json!({"type": "routine_deleted", "id": id}));
    StatusCode::NO_CONTENT
}

async fn run_routine(State(app): S, Path(id): Path<i64>) -> ApiResult<Routine> {
    let Some(mut r) = app.db.routine(id) else { return Err((StatusCode::NOT_FOUND, "no such routine".into())) };
    routines::fire(&app, &mut r, None);
    Ok(Json(r))
}

/// Other programs on this PC can trigger a routine: POST /api/hooks/<token>, any text body.
async fn webhook(State(app): S, Path(token): Path<String>, body: String) -> (StatusCode, String) {
    let Some(mut r) = app.db.routine_by_token(&token) else { return (StatusCode::NOT_FOUND, "no such webhook".into()) };
    if r.paused {
        return (StatusCode::CONFLICT, "routine is paused".into());
    }
    routines::fire(&app, &mut r, Some(body));
    (StatusCode::ACCEPTED, "started".into())
}

async fn events(State(app): S) -> Sse<impl Stream<Item = Result<SseEvent, Infallible>>> {
    let stream = BroadcastStream::new(app.events.subscribe())
        .filter_map(|r| r.ok().map(|s| Ok(SseEvent::default().data(s))));
    Sse::new(stream).keep_alive(KeepAlive::default())
}
