//! Harness adapters: each turn runs an agent CLI (Claude Code, ...) as a child process
//! and turns its JSON output into a few simple events. One adapter per CLI.
use serde_json::Value;
use tokio::process::Command;

#[derive(Debug, PartialEq)]
pub enum Event {
    Session(String),
    Text(String),
    Tool { name: String, detail: String },
    Done(String),
    Error(String),
}

pub struct Turn<'a> {
    pub prompt: &'a str,
    pub system: &'a str,
    pub model: &'a str,
    pub session: Option<&'a str>,
    pub blocked_tools: &'a [&'a str],
}

pub trait Harness: Send + Sync {
    fn id(&self) -> &'static str;
    fn label(&self) -> &'static str;
    fn models(&self) -> Vec<&'static str>;
    /// Build the command. The prompt is written to its stdin.
    fn command(&self, turn: &Turn) -> Command;
    /// Parse one stdout line into events.
    fn parse(&self, line: &str) -> Vec<Event>;
}

pub fn all() -> Vec<Box<dyn Harness>> {
    vec![Box::new(ClaudeCode)]
}

pub struct ClaudeCode;

impl Harness for ClaudeCode {
    fn id(&self) -> &'static str { "claude-code" }
    fn label(&self) -> &'static str { "Claude Code CLI" }
    fn models(&self) -> Vec<&'static str> {
        vec!["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"]
    }

    fn command(&self, t: &Turn) -> Command {
        let bin = std::env::var("NOVA_CLAUDE_BIN").unwrap_or_else(|_| "claude".into());
        let mut c = Command::new(bin);
        c.args(["-p", "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions"])
            .args(["--model", t.model, "--append-system-prompt", t.system]);
        if !t.blocked_tools.is_empty() {
            c.args(["--disallowedTools", &t.blocked_tools.join(",")]);
        }
        if let Some(s) = t.session {
            c.args(["--resume", s]);
        }
        c
    }

    fn parse(&self, line: &str) -> Vec<Event> {
        let Ok(v) = serde_json::from_str::<Value>(line) else { return vec![] };
        let mut out = vec![];
        match v["type"].as_str() {
            Some("system") => {
                if let Some(s) = v["session_id"].as_str() {
                    out.push(Event::Session(s.into()));
                }
            }
            Some("assistant") => {
                for b in v["message"]["content"].as_array().into_iter().flatten() {
                    match b["type"].as_str() {
                        Some("text") => {
                            let t = b["text"].as_str().unwrap_or("").trim();
                            if !t.is_empty() {
                                out.push(Event::Text(t.into()));
                            }
                        }
                        Some("tool_use") => out.push(Event::Tool {
                            name: b["name"].as_str().unwrap_or("tool").into(),
                            detail: tool_detail(&b["input"]),
                        }),
                        _ => {}
                    }
                }
            }
            Some("result") => {
                let text = v["result"].as_str().unwrap_or("").to_string();
                if v["is_error"].as_bool() == Some(true) {
                    out.push(Event::Error(if text.is_empty() { "The harness failed.".into() } else { text }));
                } else {
                    out.push(Event::Done(text));
                }
            }
            _ => {}
        }
        out
    }
}

/// One short line that says what a tool call does.
fn tool_detail(input: &Value) -> String {
    let s = ["command", "file_path", "path", "pattern", "query", "url", "description"]
        .iter()
        .find_map(|k| input[*k].as_str().map(String::from))
        .unwrap_or_else(|| input.to_string());
    let s = s.replace('\n', " ");
    if s.chars().count() > 160 { s.chars().take(157).collect::<String>() + "..." } else { s }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_claude_stream() {
        let h = ClaudeCode;
        assert_eq!(h.parse(r#"{"type":"system","subtype":"init","session_id":"abc"}"#), vec![Event::Session("abc".into())]);
        assert_eq!(
            h.parse(r#"{"type":"assistant","message":{"content":[{"type":"text","text":"Hi"},{"type":"tool_use","name":"Bash","input":{"command":"ls -la"}}]}}"#),
            vec![Event::Text("Hi".into()), Event::Tool { name: "Bash".into(), detail: "ls -la".into() }]
        );
        assert_eq!(h.parse(r#"{"type":"result","subtype":"success","is_error":false,"result":"Done"}"#), vec![Event::Done("Done".into())]);
        assert_eq!(h.parse(r#"{"type":"result","is_error":true,"result":"boom"}"#), vec![Event::Error("boom".into())]);
        assert!(h.parse("not json").is_empty());
    }

    #[test]
    fn passes_blocked_tools_to_claude() {
        let args = |blocked: &[&str]| {
            let t = Turn { prompt: "", system: "", model: "m", session: None, blocked_tools: blocked };
            ClaudeCode.command(&t).as_std().get_args().map(|a| a.to_string_lossy().into_owned()).collect::<Vec<_>>()
        };
        assert!(!args(&[]).contains(&"--disallowedTools".to_string()));
        let a = args(&["WebSearch", "WebFetch"]);
        let i = a.iter().position(|x| x == "--disallowedTools").unwrap();
        assert_eq!(a[i + 1], "WebSearch,WebFetch");
    }
}
