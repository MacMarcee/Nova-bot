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

pub struct Db(Mutex<Connection>);

const BOT_COLS: &str = "id, name, role, color, shape, harness, model, status, last, updated_at, session_id";

fn bot_row(r: &rusqlite::Row) -> rusqlite::Result<Bot> {
    Ok(Bot {
        id: r.get(0)?, name: r.get(1)?, role: r.get(2)?, color: r.get(3)?, shape: r.get(4)?,
        harness: r.get(5)?, model: r.get(6)?, status: r.get(7)?, last: r.get(8)?, updated_at: r.get(9)?,
        session_id: r.get(10)?,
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
             -- a crash mid-turn leaves bots 'working': reset them on start
             UPDATE bots SET status='idle' WHERE status='working';",
        )?;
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
            "INSERT INTO bots (id,name,role,color,shape,harness,model,status,last,updated_at,session_id)
             VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)
             ON CONFLICT(id) DO UPDATE SET name=?2,role=?3,color=?4,shape=?5,harness=?6,model=?7,
               status=?8,last=?9,updated_at=?10,session_id=?11",
            params![b.id, b.name, b.role, b.color, b.shape, b.harness, b.model, b.status, b.last, b.updated_at, b.session_id],
        )
        .unwrap();
    }

    pub fn delete_bot(&self, id: &str) {
        let c = self.0.lock().unwrap();
        c.execute("DELETE FROM messages WHERE bot_id=?1", [id]).unwrap();
        c.execute("DELETE FROM bots WHERE id=?1", [id]).unwrap();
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
