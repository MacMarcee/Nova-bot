// nova-app: the desktop app. Starts nova-server hidden, opens the UI in its own
// Edge app window, and stops the server when that window closes.
#![windows_subsystem = "windows"]

use std::io::{Read, Write};
use std::net::TcpStream;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const NO_WINDOW: u32 = 0x0800_0000;

#[link(name = "user32")]
extern "system" {
    fn MessageBoxW(hwnd: isize, text: *const u16, caption: *const u16, kind: u32) -> i32;
}

fn error(text: &str) -> ! {
    let w = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<u16>>();
    unsafe { MessageBoxW(0, w(text).as_ptr(), w("nova-bot").as_ptr(), 0x10) };
    std::process::exit(1);
}

/// Some(true) if nova-server answers at addr, Some(false) if something else does, None if nothing listens.
fn probe(addr: &str) -> Option<bool> {
    let mut s = TcpStream::connect_timeout(&addr.parse().ok()?, Duration::from_millis(500)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(2))).ok();
    write!(s, "GET /api/harnesses HTTP/1.0\r\nHost: {addr}\r\n\r\n").ok()?;
    let mut buf = [0u8; 64];
    let n = s.read(&mut buf).unwrap_or(0);
    Some(String::from_utf8_lossy(&buf[..n]).contains(" 200 "))
}

fn profile_in_use(profile: &Path) -> bool {
    use std::os::windows::fs::OpenOptionsExt;
    let lock = profile.join("lockfile");
    lock.exists() && std::fs::OpenOptions::new().read(true).share_mode(0).open(&lock).is_err()
}

fn edge() -> Option<PathBuf> {
    ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"].iter()
        .filter_map(|v| std::env::var(v).ok())
        .map(|d| Path::new(&d).join(r"Microsoft\Edge\Application\msedge.exe"))
        .find(|p| p.exists())
}

fn main() {
    // Exe lives in <root>\server\target\release.
    let exe = std::env::current_exe().unwrap();
    let release = exe.parent().unwrap().to_path_buf();
    let root = release.ancestors().nth(3).unwrap().to_path_buf();
    let addr = std::env::var("NOVA_ADDR").unwrap_or_else(|_| "127.0.0.1:8080".into());
    let data = root.join("data");
    std::fs::create_dir_all(&data).ok();

    let mut server = match probe(&addr) {
        Some(true) => None, // already running (start.cmd or another app window)
        Some(false) => error(&format!(
            "Another program is using {addr}.\n\nSet a free port, e.g. in PowerShell:\nsetx NOVA_ADDR 127.0.0.1:8787\nthen open nova-bot again.")),
        None => {
            let log = std::fs::File::create(data.join("server.log")).ok();
            let mut cmd = Command::new(release.join("nova-server.exe"));
            cmd.current_dir(&root).creation_flags(NO_WINDOW)
                .env("NOVA_DATA", &data).env("NOVA_WEB", root.join(r"web\dist")).env("NOVA_ADDR", &addr);
            if let Some(f) = log {
                cmd.stdout(f.try_clone().map(Stdio::from).unwrap_or(Stdio::null())).stderr(f);
            }
            let child = cmd.spawn().unwrap_or_else(|e| error(&format!("Couldn't start nova-server: {e}\n\nRun install-app.cmd first.")));
            let start = Instant::now();
            while probe(&addr) != Some(true) {
                if start.elapsed() > Duration::from_secs(20) {
                    error(&format!("nova-server didn't start. See {}", data.join("server.log").display()));
                }
                std::thread::sleep(Duration::from_millis(250));
            }
            Some(child)
        }
    };

    let url = format!("http://{addr}");
    match edge() {
        Some(edge) => {
            let profile = data.join("app-window");
            let _ = Command::new(edge)
                .arg(format!("--app={url}"))
                .arg(format!("--user-data-dir={}", profile.display()))
                .args(["--no-first-run", "--window-size=1280,820"])
                .status();
            // If a nova-bot window was already open, Edge hands over to it and returns at once.
            // Edge keeps <profile>\lockfile locked while any of its windows are open: wait for that.
            while profile_in_use(&profile) {
                std::thread::sleep(Duration::from_secs(1));
            }
        }
        None => {
            // No Edge: open the default browser and keep the server running until it's stopped.
            let _ = Command::new("cmd").args(["/c", "start", "", &url]).creation_flags(NO_WINDOW).status();
            if let Some(s) = server.as_mut() { let _ = s.wait(); }
        }
    }
    if let Some(mut s) = server { let _ = s.kill(); }
}
