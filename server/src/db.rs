//! SQLite state: bots and messages. One connection behind a mutex is plenty here.
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

pub fn now() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_millis() as i64
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Bot {
    pub id: String,
    pub name: String,
    pub role: String,
    pub color: String,
    pub shape: String,
    pub harness: String,
    pub model: String,
    pub status: String, // idle | working | needs-you | error
    pub last: String,
    pub updated_at: i64,
    #[serde(skip)]
    pub session_id: Option<String>,
    pub apps_off: Vec<String>, // app ids this bot may not use (see apps.rs)
}

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct Routine {
    pub id: i64,
    pub bot_id: String,
    pub name: String,
    pub prompt: String,
    pub kind: String,     // daily | interval | webhook (webhook-only: never runs on a timer)
    pub time: String,     // daily: "HH:MM", local time
    pub days: String,     // daily: "1,2,3" (Mon=1 .. Sun=7); empty = every day
    pub every_hours: i64, // interval
    pub token: String,    // webhook: POST /api/hooks/<token> runs it
    pub paused: bool,
    pub last_run: Option<i64>,
    pub next_run: Option<i64>,
}

#[derive(Serialize, Clone, Debug)]
pub struct Message {
    pub id: i64,
    pub bot_id: String,
    pub kind: String, // user | bot | step | error
    pub text: String,
    pub tool: Option<String>,
    pub sender: Option<String>, // another bot's id, for bot-to-bot messages
    pub created_at: i64,
}

/// A group chat: several bots in one conversation. Its messages use bot_id "g:<id>".
#[derive(Serialize, Clone, Debug)]
pub struct Group {
    pub id: String,
    pub name: String,
    pub members: Vec<String>, // bot ids, in the order they answer
    pub last: String,
    pub updated_at: i64,
}

pub struct Db(Mutex<Connection>);

const BOT_COLS: &str = "id, name, role, color, shape, harness, model, status, last, updated_at, session_id, apps_off";

fn bot_row(r: &rusqlite::Row) -> rusqlite::Result<Bot> {
    Ok(Bot {
        id: r.get(0)?, name: r.get(1)?, role: r.get(2)?, color: r.get(3)?, shape: r.get(4)?,
        harness: r.get(5)?, model: r.get(6)?, status: r.get(7)?, last: r.get(8)?, updated_at: r.get(9)?,
        session_id: r.get(10)?,
        apps_off: r.get::<_, String>(11)?.split(',').filter(|s| !s.is_empty()).map(String::from).collect(),
    })
}

const GROUP_COLS: &str = "id, name, members, last, updated_at";

fn group_row(r: &rusqlite::Row) -> rusqlite::Result<Group> {
    Ok(Group {
        id: r.get(0)?, name: r.get(1)?,
        members: r.get::<_, String>(2)?.split(',').filter(|s| !s.is_empty()).map(String::from).collect(),
        last: r.get(3)?, updated_at: r.get(4)?,
    })
}

const ROUTINE_COLS: &str = "id, bot_id, name, prompt, kind, time, days, every_hours, token, paused, last_run, next_run";

fn routine_row(r: &rusqlite::Row) -> rusqlite::Result<Routine> {
    Ok(Routine {
        id: r.get(0)?, bot_id: r.get(1)?, name: r.get(2)?, prompt: r.get(3)?, kind: r.get(4)?, time: r.get(5)?,
        days: r.get(6)?, every_hours: r.get(7)?, token: r.get(8)?, paused: r.get(9)?, last_run: r.get(10)?,
        next_run: r.get(11)?,
    })
}

impl Db {
    pub fn open(path: &str) -> rusqlite::Result<Db> {
        let c = Connection::open(path)?;
        c.execute_batch(
            "PRAGMA journal_mode=WAL;
             CREATE TABLE IF NOT EXISTS bots (
               id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, color TEXT NOT NULL,
               shape TEXT NOT NULL, harness TEXT NOT NULL, model TEXT NOT NULL,
               status TEXT NOT NULL DEFAULT 'idle', last TEXT NOT NULL DEFAULT '',
               updated_at INTEGER NOT NULL, session_id TEXT);
             CREATE TABLE IF NOT EXISTS messages (
               id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id TEXT NOT NULL, kind TEXT NOT NULL,
               text TEXT NOT NULL, tool TEXT, sender TEXT, created_at INTEGER NOT NULL);
             CREATE INDEX IF NOT EXISTS messages_bot ON messages(bot_id, id);
             CREATE TABLE IF NOT EXISTS routines (
               id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id TEXT NOT NULL, name TEXT NOT NULL,
               prompt TEXT NOT NULL, kind TEXT NOT NULL, time TEXT NOT NULL DEFAULT '',
               days TEXT NOT NULL DEFAULT '', every_hours INTEGER NOT NULL DEFAULT 0,
               token TEXT NOT NULL UNIQUE, paused INTEGER NOT NULL DEFAULT 0,
               last_run INTEGER, next_run INTEGER);
             CREATE TABLE IF NOT EXISTS bot_groups (
               id TEXT PRIMARY KEY, name TEXT NOT NULL, members TEXT NOT NULL DEFAULT '',
               last TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL);
             CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
             -- a crash mid-turn leaves bots 'working': reset them on start
             UPDATE bots SET status='idle' WHERE status='working';",
        )?;
        // Columns added after the first release. Fails harmlessly when already there.
        let _ = c.execute("ALTER TABLE bots ADD COLUMN apps_off TEXT NOT NULL DEFAULT ''", []);
        Ok(Db(Mutex::new(c)))
    }

    pub fn bots(&self) -> Vec<Bot> {
        let c = self.0.lock().unwrap();
        let mut s = c.prepare(&format!("SELECT {BOT_COLS} FROM bots ORDER BY updated_at DESC")).unwrap();
        s.query_map([], bot_row).unwrap().filter_map(Result::ok).collect()
    }

    pub fn bot(&self, id: &str) -> Option<Bot> {
        let c = self.0.lock().unwrap();
        c.query_row(&format!("SELECT {BOT_COLS} FROM bots WHERE id=?1"), [id], bot_row).optional().unwrap()
    }

    pub fn save_bot(&self, b: &Bot) {
        let c = self.0.lock().unwrap();
        c.execute(
            "INSERT INTO bots (id,name,role,color,shape,harness,model,status,last,updated_at,session_id,apps_off)
             VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)
             ON CONFLICT(id) DO UPDATE SET name=?2,role=?3,color=?4,shape=?5,harness=?6,model=?7,
               status=?8,last=?9,updated_at=?10,session_id=?11,apps_off=?12",
            params![b.id, b.name, b.role, b.color, b.shape, b.harness, b.model, b.status, b.last, b.updated_at, b.session_id, b.apps_off.join(",")],
        )
        .unwrap();
    }

    pub fn delete_bot(&self, id: &str) {
        let c = self.0.lock().unwrap();
        c.execute("DELETE FROM messages WHERE bot_id=?1", [id]).unwrap();
        c.execute("DELETE FROM routines WHERE bot_id=?1", [id]).unwrap();
        c.execute("DELETE FROM bots WHERE id=?1", [id]).unwrap();
    }

    pub fn groups(&self) -> Vec<Group> {
        let c = self.0.lock().unwrap();
        let mut s = c.prepare(&format!("SELECT {GROUP_COLS} FROM bot_groups ORDER BY updated_at DESC")).unwrap();
        s.query_map([], group_row).unwrap().filter_map(Result::ok).collect()
    }

    pub fn group(&self, id: &str) -> Option<Group> {
        let c = self.0.lock().unwrap();
        c.query_row(&format!("SELECT {GROUP_COLS} FROM bot_groups WHERE id=?1"), [id], group_row).optional().unwrap()
    }

    pub fn save_group(&self, g: &Group) {
        self.0.lock().unwrap()
            .execute(
                "INSERT INTO bot_groups (id,name,members,last,updated_at) VALUES (?1,?2,?3,?4,?5)
                 ON CONFLICT(id) DO UPDATE SET name=?2,members=?3,last=?4,updated_at=?5",
                params![g.id, g.name, g.members.join(","), g.last, g.updated_at],
            )
            .unwrap();
    }

    pub fn delete_group(&self, id: &str) {
        let c = self.0.lock().unwrap();
        c.execute("DELETE FROM messages WHERE bot_id=?1", [format!("g:{id}")]).unwrap();
        c.execute("DELETE FROM bot_groups WHERE id=?1", [id]).unwrap();
    }

    pub fn routines(&self) -> Vec<Routine> {
        let c = self.0.lock().unwrap();
        let mut s = c.prepare(&format!("SELECT {ROUTINE_COLS} FROM routines ORDER BY id")).unwrap();
        s.query_map([], routine_row).unwrap().filter_map(Result::ok).collect()
    }

    pub fn routine(&self, id: i64) -> Option<Routine> {
        let c = self.0.lock().unwrap();
        c.query_row(&format!("SELECT {ROUTINE_COLS} FROM routines WHERE id=?1"), [id], routine_row).optional().unwrap()
    }

    pub fn routine_by_token(&self, token: &str) -> Option<Routine> {
        let c = self.0.lock().unwrap();
        c.query_row(&format!("SELECT {ROUTINE_COLS} FROM routines WHERE token=?1"), [token], routine_row).optional().unwrap()
    }

    pub fn due_routines(&self, now: i64) -> Vec<Routine> {
        let c = self.0.lock().unwrap();
        let mut s = c
            .prepare(&format!("SELECT {ROUTINE_COLS} FROM routines WHERE paused=0 AND next_run IS NOT NULL AND next_run<=?1"))
            .unwrap();
        s.query_map([now], routine_row).unwrap().filter_map(Result::ok).collect()
    }

    /// Insert when id is 0 (and set it), else update.
    pub fn save_routine(&self, r: &mut Routine) {
        let c = self.0.lock().unwrap();
        if r.id == 0 {
            c.execute(
                "INSERT INTO routines (bot_id,name,prompt,kind,time,days,every_hours,token,paused,last_run,next_run)
                 VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
                params![r.bot_id, r.name, r.prompt, r.kind, r.time, r.days, r.every_hours, r.token, r.paused, r.last_run, r.next_run],
            )
            .unwrap();
            r.id = c.last_insert_rowid();
        } else {
            c.execute(
                "UPDATE routines SET bot_id=?2,name=?3,prompt=?4,kind=?5,time=?6,days=?7,every_hours=?8,token=?9,
                   paused=?10,last_run=?11,next_run=?12 WHERE id=?1",
                params![r.id, r.bot_id, r.name, r.prompt, r.kind, r.time, r.days, r.every_hours, r.token, r.paused, r.last_run, r.next_run],
            )
            .unwrap();
        }
    }

    pub fn delete_routine(&self, id: i64) {
        self.0.lock().unwrap().execute("DELETE FROM routines WHERE id=?1", [id]).unwrap();
    }

    pub fn settings(&self) -> std::collections::HashMap<String, String> {
        let c = self.0.lock().unwrap();
        let mut s = c.prepare("SELECT key, value FROM settings").unwrap();
        s.query_map([], |r| Ok((r.get(0)?, r.get(1)?))).unwrap().filter_map(Result::ok).collect()
    }

    pub fn setting(&self, key: &str) -> String {
        self.settings().remove(key).unwrap_or_default()
    }

    pub fn set_setting(&self, key: &str, value: &str) {
        self.0.lock().unwrap()
            .execute("INSERT INTO settings (key,value) VALUES (?1,?2) ON CONFLICT(key) DO UPDATE SET value=?2", [key, value])
            .unwrap();
    }

    pub fn add_message(&self, bot_id: &str, kind: &str, text: &str, tool: Option<&str>, sender: Option<&str>) -> Message {
        let c = self.0.lock().unwrap();
        let created_at = now();
        c.execute(
            "INSERT INTO messages (bot_id,kind,text,tool,sender,created_at) VALUES (?1,?2,?3,?4,?5,?6)",
            params![bot_id, kind, text, tool, sender, created_at],
        )
        .unwrap();
        Message {
            id: c.last_insert_rowid(), bot_id: bot_id.into(), kind: kind.into(), text: text.into(),
            tool: tool.map(Into::into), sender: sender.map(Into::into), created_at,
        }
    }

    pub fn messages(&self, bot_id: &str, limit: i64) -> Vec<Message> {
        let c = self.0.lock().unwrap();
        let mut s = c
            .prepare(
                "SELECT id,bot_id,kind,text,tool,sender,created_at FROM
                   (SELECT * FROM messages WHERE bot_id=?1 ORDER BY id DESC LIMIT ?2) ORDER BY id",
            )
            .unwrap();
        s.query_map(params![bot_id, limit], |r| {
            Ok(Message {
                id: r.get(0)?, bot_id: r.get(1)?, kind: r.get(2)?, text: r.get(3)?, tool: r.get(4)?,
                sender: r.get(5)?, created_at: r.get(6)?,
            })
        })
        .unwrap()
        .filter_map(Result::ok)
        .collect()
    }
}
