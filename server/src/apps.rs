//! "Apps": groups of agent tools a bot can be allowed or blocked from using.
//! Blocking an app passes its tool names to the harness (Claude Code: --disallowedTools).
use serde_json::{json, Value};

pub struct App {
    pub id: &'static str,
    pub label: &'static str,
    pub about: &'static str,
    pub tools: &'static [&'static str],
}

pub const ALL: &[App] = &[
    App { id: "web", label: "Web", about: "Search the web and read pages.", tools: &["WebSearch", "WebFetch"] },
    App {
        id: "files", label: "Files",
        about: "Read and edit files on this PC. Off also stops the bot reading its MEMORY.md.",
        tools: &["Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep"],
    },
    App {
        id: "terminal", label: "Terminal",
        about: "Run commands on this PC. Off also stops the bot messaging other bots.",
        tools: &["Bash", "PowerShell"],
    },
    App { id: "helpers", label: "Helpers", about: "Start sub-agents to split up big tasks.", tools: &["Task", "Agent"] },
];

pub fn list() -> Value {
    json!(ALL.iter().map(|a| json!({"id": a.id, "label": a.label, "about": a.about, "tools": a.tools})).collect::<Vec<_>>())
}

pub fn is_app(id: &str) -> bool {
    ALL.iter().any(|a| a.id == id)
}

/// Tool names to block for a bot with these apps turned off.
pub fn blocked_tools(apps_off: &[String]) -> Vec<&'static str> {
    ALL.iter().filter(|a| apps_off.iter().any(|o| o == a.id)).flat_map(|a| a.tools.iter().copied()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_only_tools_of_apps_that_are_off() {
        assert!(blocked_tools(&[]).is_empty());
        assert_eq!(blocked_tools(&["web".into()]), vec!["WebSearch", "WebFetch"]);
        assert_eq!(blocked_tools(&["nope".into()]), Vec::<&str>::new());
    }
}
