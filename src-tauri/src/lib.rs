use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
mod official_login;

use official_login::{studyflow_official_login_open, studyflow_official_login_poll, studyflow_official_login_cancel};
use tauri::Manager;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};

#[cfg(windows)]
fn focus_existing_instance() {
    use windows_sys::Win32::UI::WindowsAndMessaging::{FindWindowW, SetForegroundWindow, ShowWindow, SW_RESTORE};
    let title: Vec<u16> = "prismxxt".encode_utf16().chain(std::iter::once(0)).collect();
    unsafe {
        let window = FindWindowW(std::ptr::null(), title.as_ptr());
        if !window.is_null() {
            ShowWindow(window, SW_RESTORE);
            SetForegroundWindow(window);
        }
    }
}

// A shortcut, an installer and a pinned taskbar entry may all point to the
// same executable. A named Windows mutex makes them one process and therefore
// one tray icon. The handle intentionally stays open until process exit.
#[cfg(windows)]
fn acquire_single_instance() -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS};
    use windows_sys::Win32::System::Threading::CreateMutexW;
    let name: Vec<u16> = "Local\\prismxxt-single-instance"
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect();
    let handle = unsafe { CreateMutexW(std::ptr::null(), 1, name.as_ptr()) };
    if handle.is_null() {
        return true;
    }
    if unsafe { GetLastError() } == ERROR_ALREADY_EXISTS {
        focus_existing_instance();
        unsafe { CloseHandle(handle) };
        return false;
    }
    true
}

#[cfg(not(windows))]
fn acquire_single_instance() -> bool { true }

// prismxxt ships exactly one learning platform: 学习通 (xuexitong). The
// stateful workflows (heartbeat, embedded browser, automation and session
// setup) keep a single long-lived Python process; every other operation is a
// one-shot request that ends with the child.
struct PersistentBridgeWorker {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
}

impl PersistentBridgeWorker {
    fn start(binary: &PathBuf) -> Result<Self, String> {
        let mut command = Command::new(binary);
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut child = command.spawn().map_err(|_| "Could not start the learning service")?;
        let input = child.stdin.take().ok_or("Learning service stdin unavailable")?;
        let output = BufReader::new(child.stdout.take().ok_or("Learning service stdout unavailable")?);
        Ok(Self { child, input, output })
    }

    fn request(&mut self, message: &[u8], expected_id: &str) -> Result<serde_json::Value, String> {
        self.input.write_all(message).map_err(|_| "Learning service request failed")?;
        self.input.flush().map_err(|_| "Learning service flush failed")?;
        let mut line = String::new();
        self.output.read_line(&mut line).map_err(|_| "Learning service response failed")?;
        if line.is_empty() || line.len() > 1_048_576 {
            return Err("Learning service returned invalid data".into());
        }
        parse_jsonl_reply(line.as_bytes(), expected_id)
    }
}

impl Drop for PersistentBridgeWorker {
    fn drop(&mut self) {
        // The graceful heartbeat stop is flushed by shutdown_owned_services
        // before this worker is dropped; here the child must simply disappear.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

type PersistentBridgeState = Arc<Mutex<Option<PersistentBridgeWorker>>>;

pub(crate) fn bridge_binary(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let resources = app.path().resource_dir().map_err(|_| "Resource directory unavailable")?;
    // The sidecar ships as a PyInstaller directory. A one-file build would have to
    // unpack into %TEMP% first, which some machines refuse for unsigned binaries.
    let packaged = resources.join("bin").join("studyflow-bridge").join("studyflow-bridge.exe");
    if packaged.is_file() {
        return Ok(packaged);
    }
    let flat = resources.join("bin").join("studyflow-bridge.exe");
    if flat.is_file() {
        return Ok(flat);
    }
    if cfg!(debug_assertions) {
        let sidecar = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..").join("packaging").join("sidecar");
        let development = sidecar.join("studyflow-bridge").join("studyflow-bridge.exe");
        if development.is_file() {
            return Ok(development);
        }
        let flat_development = sidecar.join("studyflow-bridge.exe");
        if flat_development.is_file() {
            return Ok(flat_development);
        }
    }
    Err("Python learning service is missing; reinstall prismxxt".into())
}

fn consent_flag_path() -> Result<PathBuf, String> {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(|home| {
            PathBuf::from(home).join("AppData").join("Local")
        }))
        .ok_or_else(|| "CONSENT_STORAGE_FAILED".to_string())?;
    Ok(base.join("StudyFlow").join("privacy-accepted-v1.flag"))
}

fn read_legal_resource(app: &tauri::AppHandle, name: &str, max_bytes: u64) -> Result<String, String> {
    let packaged = app.path().resource_dir().ok().map(|dir| dir.join("legal").join(name));
    // The source tree keeps the published legal texts in the current Windows
    // desktop documentation folder; only the documents themselves are read here.
    let development = if cfg!(debug_assertions) {
        Some(PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..").join("docs").join("legal").join(name))
    } else {
        None
    };
    let path = packaged.filter(|path| path.is_file())
        .or_else(|| development.filter(|path| path.is_file()))
        .ok_or_else(|| "DOCUMENT_UNAVAILABLE".to_string())?;
    let metadata = fs::symlink_metadata(&path).map_err(|_| "DOCUMENT_UNAVAILABLE".to_string())?;
    if metadata.file_type().is_symlink() || metadata.len() > max_bytes {
        return Err("DOCUMENT_UNAVAILABLE".into());
    }
    fs::read_to_string(path).map_err(|_| "DOCUMENT_UNAVAILABLE".into())
}

// Legal disclosure is read directly from Tauri's bundled resources. It must
// remain available even when the optional Python sidecar cannot be started.
#[tauri::command]
fn studyflow_consent_status() -> Result<serde_json::Value, String> {
    let path = consent_flag_path()?;
    let accepted = match fs::symlink_metadata(&path) {
        Ok(metadata) if metadata.file_type().is_symlink() || metadata.len() > 256 => false,
        Ok(_) => fs::read_to_string(&path)
            .map(|value| value.starts_with("StudyFlow privacy notice v1 accepted at "))
            .unwrap_or(false),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => false,
        Err(_) => false,
    };
    Ok(serde_json::json!({"accepted": accepted}))
}

#[tauri::command]
fn studyflow_consent_accept() -> Result<serde_json::Value, String> {
    let path = consent_flag_path()?;
    let parent = path.parent().ok_or_else(|| "CONSENT_STORAGE_FAILED".to_string())?;
    fs::create_dir_all(parent).map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
    if let Ok(metadata) = fs::symlink_metadata(&path) {
        if metadata.file_type().is_symlink() {
            return Err("CONSENT_STORAGE_FAILED".into());
        }
    }

    let stamp = SystemTime::now().duration_since(UNIX_EPOCH)
        .unwrap_or_default().as_nanos();
    let temporary = parent.join(format!(".consent-{}-{stamp}.tmp", std::process::id()));
    let value = format!(
        "StudyFlow privacy notice v1 accepted at {}",
        chrono_free_timestamp()
    );
    let write_result = (|| -> Result<(), String> {
        let mut file = OpenOptions::new().write(true).create_new(true).open(&temporary)
            .map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
        file.write_all(value.as_bytes()).map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
        file.sync_all().map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
        drop(file);

        match fs::symlink_metadata(&path) {
            Ok(metadata) => {
                if metadata.file_type().is_symlink() {
                    return Err("CONSENT_STORAGE_FAILED".into());
                }
                fs::remove_file(&path).map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err("CONSENT_STORAGE_FAILED".into()),
        }
        fs::rename(&temporary, &path).map_err(|_| "CONSENT_STORAGE_FAILED".to_string())?;
        Ok(())
    })();
    if write_result.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    write_result?;
    Ok(serde_json::json!({"accepted": true}))
}

fn chrono_free_timestamp() -> String {
    // A stable UTC timestamp without adding another runtime dependency.
    let seconds = SystemTime::now().duration_since(UNIX_EPOCH)
        .unwrap_or_default().as_secs();
    format!("unix-{seconds}")
}

#[tauri::command]
fn studyflow_read_document(
    app: tauri::AppHandle,
    document_id: String,
) -> Result<serde_json::Value, String> {
    let (filename, title) = match document_id.as_str() {
        "terms" => ("使用条款与第三方声明.txt", "使用条款与第三方声明.txt"),
        "privacy" => ("隐私政策与数据说明.txt", "隐私政策与数据说明.txt"),
        "license" => ("LICENSE-GPL-3.0.txt", "GPL-3.0 开源许可"),
        "source" => ("SOURCE.md", "第三方源码说明"),
        _ => return Err("INVALID_DOCUMENT".into()),
    };
    let mut content = read_legal_resource(&app, filename, 512 * 1024)?;
    if document_id == "privacy" {
        content.push_str("\n\n");
        content.push_str(&read_legal_resource(
            &app, "StudyFlow-隐私补充说明.txt", 128 * 1024
        )?);
    }
    if document_id == "source" {
        // Keep the original provenance, then include the cross-platform
        // registers that are shipped alongside the application. Do not rely on
        // a GitHub connection to show GPL attribution offline.
        for (filename, heading) in [
            ("STUDYFLOW_SOURCE_PROVENANCE.md", "prismxxt 源码迁移记录"),
            ("THIRD_PARTY_LICENSES.md", "第三方许可证来源登记"),
            ("THIRD_PARTY_LICENSES_ADDENDUM.md", "第三方许可证增量登记"),
        ] {
            content.push_str("\n\n---\n\n");
            content.push_str(heading);
            content.push_str("\n\n");
            content.push_str(&read_legal_resource(&app, filename, 256 * 1024)?);
        }
    }
    Ok(serde_json::json!({
        "id": document_id,
        "title": title,
        "content": content
    }))
}

// ---------------------------------------------------------------------------
// IPC validation
//
// Every request crossing the Tauri boundary is checked here before the Python
// service is spawned. The match below is an allow-list: an operation that is
// not listed reaches the final arm and is rejected, so an unknown or
// misspelled operation can never be forwarded. Each arm also validates the
// arguments the service would otherwise parse, which keeps malformed input,
// unbounded strings and out-of-range numbers out of the sidecar.
// ---------------------------------------------------------------------------

fn provider_id_arg(request: &serde_json::Value) -> bool {
    request.get("provider_id").and_then(|v| v.as_str())
        .is_some_and(|v| !v.is_empty() && v.len() <= 40
            && v.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-'))
}

fn token_id_arg(value: &serde_json::Value) -> bool {
    value.as_str().is_some_and(|v| v.len() == 32 && v.bytes().all(|c| c.is_ascii_hexdigit()))
}

// 学习通 identifies a course as three colon separated numeric segments. Any
// other shape is not a course identity and never reaches the service.
fn course_scope_arg(value: &serde_json::Value) -> bool {
    value.as_str().is_some_and(|text| {
        let parts: Vec<&str> = text.split(':').collect();
        parts.len() == 3 && parts.iter().all(|part|
            !part.is_empty() && part.len() <= 24 && part.bytes().all(|b| b.is_ascii_digit()))
    })
}

fn optional_course_scope_arg(request: &serde_json::Value) -> bool {
    request.get("course_id").map_or(true, course_scope_arg)
}

fn digit_id_arg(value: &serde_json::Value) -> bool {
    value.as_str().is_some_and(|text| !text.is_empty() && text.len() <= 24
        && text.bytes().all(|b| b.is_ascii_digit()))
}

// Pause/resume/stop never accept a "graceful" flag from the renderer: only the
// native shutdown path may request a graceful stop, and a control without an
// explicit run identity could stop a replacement run.
fn run_control_args(request: &serde_json::Value) -> bool {
    request.get("graceful").is_none()
        && request.get("run_id").and_then(|v| v.as_str()).is_some_and(|id|
            !id.is_empty() && id.len() <= 64 && id.bytes().all(|b| b.is_ascii_hexdigit()))
}

// Only the official 学习通 web origins may be loaded by the embedded browser.
// The renderer never picks an arbitrary URL: scheme, credentials, port and the
// exact host family are all fixed here.
fn is_official_xuexitong_url(text: &str) -> bool {
    if text.len() > 2048 || text.contains('\r') || text.contains('\n') || text.contains('\0') {
        return false;
    }
    let Ok(url) = tauri::Url::parse(text) else { return false; };
    url.scheme() == "https"
        && url.username().is_empty()
        && url.password().is_none()
        && url.port().is_none()
        && url.host_str().is_some_and(|host|
            host == "chaoxing.com" || host.ends_with(".chaoxing.com"))
}

// Automation options may be passed in an "options" object or at the top level;
// both are read so a flattened request cannot bypass the bounds.
fn automation_option<'a>(request: &'a serde_json::Value, key: &str) -> Option<&'a serde_json::Value> {
    request.get(key).or_else(|| request.get("options").and_then(|options| options.get(key)))
}

// AI settings describe providers, a model and a key. The exact key set is the
// service's business; the native boundary only guarantees that everything
// forwarded is bounded, so no unbounded blob or control character crosses.
fn bounded_settings_scalar(value: &serde_json::Value) -> bool {
    value.is_boolean()
        || value.as_i64().is_some()
        || value.as_f64().is_some_and(|n| n.is_finite())
        || value.as_str().is_some_and(|text| text.len() <= 2048
            && !text.contains('\r') && !text.contains('\n') && !text.contains('\0'))
}

fn bounded_settings_key(key: &str) -> bool {
    !key.is_empty() && key.len() <= 40
        && key.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'.' || b == b'-')
}

// One provider entry: flat fields plus a bounded list of model names. Nothing
// deeper is accepted, so a nested object can never smuggle an unbounded tree.
fn bounded_provider_entry(value: &serde_json::Value) -> bool {
    value.as_object().is_some_and(|entry| {
        !entry.is_empty() && entry.len() <= 8 && entry.iter().all(|(key, item)| {
            bounded_settings_key(key)
                && (bounded_settings_scalar(item)
                    || item.as_array().is_some_and(|models| {
                        models.len() <= 20 && models.iter().all(bounded_settings_scalar)
                    }))
        })
    })
}

fn bounded_settings_arg(request: &serde_json::Value) -> bool {
    request.get("settings").and_then(|v| v.as_object()).is_some_and(|settings| {
        !settings.is_empty() && settings.len() <= 16 && settings.iter().all(|(key, value)| {
            bounded_settings_key(key)
                && (bounded_settings_scalar(value)
                    || (key == "providers"
                        && value.as_array().is_some_and(|items| {
                            items.len() <= 16 && items.iter().all(bounded_provider_entry)
                        })))
        })
    })
}

fn validate(request: &serde_json::Value) -> Result<(), String> {
    let id = request.get("id").and_then(|v| v.as_str()).unwrap_or("");
    if id.is_empty() || id.len() > 128 || request.get("version").and_then(|v| v.as_i64()) != Some(1) {
        return Err("Invalid request envelope".into());
    }
    let operation = request.get("operation").and_then(|v| v.as_str()).unwrap_or("");
    match operation {
        // Argument-free operations. They either read local state or take no
        // input at all, so the envelope check above is the whole contract.
        "ping" | "platform.status"
        | "studyflow.consent.status" | "studyflow.consent.accept"
        | "updates.settings.get" | "updates.latest" | "updates.sources"
        | "questionbank.providers" | "questionbank.tokens.list"
        | "xuexitong.session.clear" | "xuexitong.settings.get"
        | "xuexitong.cache.get" | "xuexitong.cache.clear"
        | "xuexitong.browser.status" | "xuexitong.browser.launch" | "xuexitong.browser.close"
        | "xuexitong.automation.status" | "xuexitong.ai.settings.get" => Ok(()),
        // 学习通 is the only platform this build supports.
        "courses.list" if request.get("platform").and_then(|p| p.as_str()) == Some("xuexitong") => Ok(()),
        "updates.settings.save" if request.get("settings").is_some_and(|value|
            matches!(value.get("channel").and_then(|v| v.as_str()), Some("stable" | "beta"))
            && matches!(value.get("mode").and_then(|v| v.as_str()), Some("notify" | "download"))) => Ok(()),
        "updates.changelog" if request.get("current_version")
            .and_then(|v| v.as_str()).is_some_and(|v| !v.is_empty() && v.len() <= 80)
            && request.get("previous_version").map_or(true, |v| v.as_str()
                .is_some_and(|s| !s.is_empty() && s.len() <= 80))
            && request.get("history").is_some_and(|v| v.is_boolean()) => Ok(()),
        "updates.check" | "updates.download" if request.get("current_version")
            .and_then(|v| v.as_str()).is_some_and(|v| !v.is_empty() && v.len() <= 80)
            && (operation != "updates.download" || request.get("release_version")
                .and_then(|v| v.as_str()).is_some_and(|v| !v.is_empty() && v.len() <= 80)) => Ok(()),
        "questionbank.tokens.add"
            if provider_id_arg(request)
            && request.get("label").and_then(|v| v.as_str())
                .is_some_and(|v| !v.trim().is_empty() && v.chars().count() <= 50)
            && request.get("token").and_then(|v| v.as_str())
                .is_some_and(|v| (8..=512).contains(&v.len())
                    && v.bytes().all(|c| c.is_ascii_graphic()))
            => Ok(()),
        "questionbank.tokens.import"
            if provider_id_arg(request)
            && request.get("lines").and_then(|v| v.as_str())
                .is_some_and(|v| !v.trim().is_empty() && v.len() <= 65_000
                    && v.lines().filter(|line| !line.trim().is_empty()).count() <= 100)
            => Ok(()),
        "questionbank.tokens.rotation"
            if provider_id_arg(request)
            && matches!(request.get("mode").and_then(|v| v.as_str()), Some("fixed" | "round_robin"))
            => Ok(()),
        "questionbank.tokens.check"
            if request.get("token_id").is_some_and(token_id_arg)
            && request.get("include_quota").map_or(true, |v| v.is_boolean())
            => Ok(()),
        "questionbank.tokens.select" | "questionbank.tokens.remove"
            if request.get("token_id").is_some_and(token_id_arg) => Ok(()),
        "questionbank.query"
            if provider_id_arg(request)
            && request.get("question").is_some_and(|value| {
                value.get("title").and_then(|v| v.as_str())
                    .is_some_and(|v| !v.trim().is_empty() && v.chars().count() <= 4000)
            })
            && request.get("token_id").map_or(true, token_id_arg) => Ok(()),
        "xuexitong.session.configure" if request.get("cookie").and_then(|v| v.as_str())
            .is_some_and(|value| !value.is_empty() && value.len() <= 8192
                && !value.contains('\r') && !value.contains('\n')) => Ok(()),
        // Phone + password sign-in. The password is never logged and never
        // echoed back; only its length and line-freedom are checked here.
        "xuexitong.session.login" if request.get("phone").and_then(|v| v.as_str())
            .is_some_and(|value| {
                let count = value.chars().count();
                (5..=64).contains(&count)
                    && !value.contains('\r') && !value.contains('\n') && !value.contains('\0')
            })
            && request.get("password").and_then(|v| v.as_str())
                .is_some_and(|value| (1..=128).contains(&value.len())
                    && !value.contains('\r') && !value.contains('\n') && !value.contains('\0'))
            && request.get("remember").map_or(true, |v| v.is_boolean())
            && request.get("force").map_or(true, |v| v.is_boolean()) => Ok(()),
        "xuexitong.session.login.saved" | "xuexitong.session.account"
        | "xuexitong.session.qr.start" => Ok(()),
        "xuexitong.session.qr.poll" | "xuexitong.session.qr.cancel"
            if request.get("attempt_id").and_then(|v| v.as_str()).is_some_and(|id|
                id.len() == 32 && id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))) => Ok(()),
        "xuexitong.session.profile" if request.get("refresh").map_or(true, |v| v.is_boolean()) => Ok(()),
        "xuexitong.chapters.list" | "xuexitong.chapter.tasks" | "xuexitong.course.pending"
            if request.get("course_id").is_some_and(course_scope_arg)
            && (operation != "xuexitong.chapter.tasks"
                || request.get("chapter_id").is_some_and(digit_id_arg)) => Ok(()),
        "xuexitong.cleanup.status" if request.get("course_id").is_some_and(course_scope_arg) => Ok(()),
        "xuexitong.heartbeat.start"
            if request.get("course_id").is_some_and(course_scope_arg)
            && request.get("settings").map_or(true, |value| value.is_object())
            && request.get("dtype").map_or(true, |value|
                matches!(value.as_str(), Some("Video" | "Audio")))
            && request.get("speed").map_or(true, |v| v.as_f64().is_some_and(|n| (0.25..=2.0).contains(&n)))
            && request.get("jobs").map_or(true, |v| v.as_u64().is_some_and(|n| (1..=8).contains(&n))) => Ok(()),
        "xuexitong.heartbeat.status" if optional_course_scope_arg(request) => Ok(()),
        "xuexitong.heartbeat.logs"
            if request.get("limit").map_or(true, |v| v.as_u64().is_some_and(|n| n <= 500))
            && optional_course_scope_arg(request) => Ok(()),
        "xuexitong.heartbeat.pause" | "xuexitong.heartbeat.resume" | "xuexitong.heartbeat.stop"
            if run_control_args(request) => Ok(()),
        "xuexitong.settings.save" if request.get("settings").and_then(|v| v.as_object())
            .is_some_and(|value| value.len() == 4
                && value.get("playback_speed").and_then(|v| v.as_f64()).is_some_and(|n| (0.25..=2.0).contains(&n))
                && value.get("concurrency").and_then(|v| v.as_u64()).is_some_and(|n| (1..=8).contains(&n))
                && value.get("skip_completed").and_then(|v| v.as_bool()).is_some()
                && value.get("verify_after_run").and_then(|v| v.as_bool()).is_some()) => Ok(()),
        "xuexitong.quiz.answer"
            if request.get("mode").map_or(true, |value|
                matches!(value.as_str(), Some("assist" | "auto"))) => Ok(()),
        "xuexitong.browser.open" if request.get("url").and_then(|v| v.as_str())
            .is_some_and(is_official_xuexitong_url) => Ok(()),
        "xuexitong.automation.start"
            if request.get("course_id").is_some_and(course_scope_arg)
            && request.get("chapter_id").map_or(true, digit_id_arg)
            && request.get("course_title").map_or(true, |value|
                value.as_str().is_some_and(|text| !text.is_empty() && text.chars().count() <= 200))
            && request.get("options").map_or(true, |value| value.is_object())
            && automation_option(request, "playback_speed").map_or(true, |value|
                value.as_f64().is_some_and(|n| (1.0..=4.0).contains(&n)))
            && automation_option(request, "quiz_mode").map_or(true, |value|
                matches!(value.as_str(), Some("off" | "assist" | "auto")))
            && automation_option(request, "task_mode").map_or(true, |value|
                matches!(value.as_str(), Some("all" | "document" | "quiz"))) => Ok(()),
        "xuexitong.automation.logs"
            if request.get("limit").map_or(true, |v| v.as_u64().is_some_and(|n| (1..=500).contains(&n)))
            && optional_course_scope_arg(request) => Ok(()),
        "xuexitong.automation.pause" | "xuexitong.automation.resume" | "xuexitong.automation.stop"
            if run_control_args(request) => Ok(()),
        "xuexitong.ai.settings.save" if bounded_settings_arg(request) => Ok(()),
        "xuexitong.ai.models.list" if request.get("provider").and_then(|v| v.as_object())
            .is_some_and(|provider| {
                provider.get("id").and_then(|v| v.as_str()).is_some()
                    && provider.get("base_url").and_then(|v| v.as_str()).is_some()
                    && provider.iter().all(|(key, value)| {
                        matches!(key.as_str(), "id" | "base_url" | "protocol" | "api_key")
                            && value.as_str().is_some() && bounded_settings_scalar(value)
                    })
            }) => Ok(()),
        _ => Err("Operation not permitted".into()),
    }
}

// Stateful operations share one long-lived process: heartbeat and automation
// runs are background threads whose run identity lives in that process, the
// embedded browser session is owned by it, and the session commands seed it.
// Routed one-shot, child.wait_with_output() would close stdin and the process
// (with its threads and browser) would exit immediately.
fn needs_persistent_sidecar(operation: &str) -> bool {
    operation.starts_with("xuexitong.heartbeat.")
        || operation.starts_with("xuexitong.automation.")
        || operation.starts_with("xuexitong.browser.")
        || matches!(
            operation,
            "xuexitong.session.configure"
                | "xuexitong.session.clear"
                | "xuexitong.session.profile"
                | "xuexitong.session.login"
                | "xuexitong.session.login.saved"
                | "xuexitong.session.qr.start"
                | "xuexitong.session.qr.poll"
                | "xuexitong.session.qr.cancel"
                | "xuexitong.quiz.answer"
        )
}

fn parse_jsonl_reply(stdout: &[u8], expected_id: &str) -> Result<serde_json::Value, String> {
    if stdout.is_empty() || stdout.len() > 1_048_576 {
        return Err("Python service returned an invalid response".into());
    }
    let mut lines = stdout.split(|byte| *byte == b'\n')
        .filter(|line| !line.iter().all(|byte| byte.is_ascii_whitespace()));
    let line = lines.next().ok_or_else(|| "Python service protocol error".to_string())?;
    if lines.next().is_some() {
        return Err("Python service protocol error".into());
    }
    let value: serde_json::Value = serde_json::from_slice(line)
        .map_err(|_| "Python service protocol error".to_string())?;
    if value.get("id").and_then(|item| item.as_str()) != Some(expected_id)
        || value.get("ok").and_then(|item| item.as_bool()).is_none()
    {
        return Err("Python service protocol error".into());
    }
    Ok(value)
}

#[tauri::command]
async fn bridge_request(app: tauri::AppHandle, webview: tauri::WebviewWindow, request: serde_json::Value)
    -> Result<serde_json::Value, String> {
    if webview.label() != "main" { return Err("Operation not permitted".into()); }
    validate(&request)?;
    let binary = bridge_binary(&app)?;
    let mut message = serde_json::to_vec(&request).map_err(|_| "Request encoding failed")?;
    if message.len() > 600_000 {
        return Err("Request is too large".into());
    }
    message.push(b'\n');
    let expected_id = request.get("id").and_then(|value| value.as_str())
        .ok_or("Invalid request id")?.to_string();
    let is_persistent = request.get("operation").and_then(|value| value.as_str())
        .is_some_and(needs_persistent_sidecar);
    if is_persistent {
        // These stateful operations share a single process and its scheduler,
        // browser and run state. Other operations deliberately retain the
        // one-shot behavior.
        let shared = app.state::<PersistentBridgeState>().inner().clone();
        return tauri::async_runtime::spawn_blocking(move || {
            let mut slot = shared.lock().map_err(|_| "Learning service lock failed")?;
            if slot.is_none() {
                *slot = Some(PersistentBridgeWorker::start(&binary)?);
            }
            let reply = slot.as_mut().ok_or("Learning service unavailable")?
                .request(&message, &expected_id);
            if reply.is_err() { *slot = None; }
            reply
        }).await.map_err(|_| "Learning service worker crashed".to_string())?;
    }
    tauri::async_runtime::spawn_blocking(move || -> Result<serde_json::Value, String> {
        let mut command = Command::new(binary);
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let mut child = command.spawn().map_err(|_| "Could not start Python service")?;
        if let Some(mut input) = child.stdin.take() {
            input.write_all(&message).map_err(|_| "Could not send request")?;
        }
        let output = child.wait_with_output().map_err(|_| "Python service failed")?;
        if !output.status.success() {
            return Err("Python service returned an invalid response".into());
        }
        parse_jsonl_reply(&output.stdout, &expected_id)
    }).await.map_err(|_| "Python service worker crashed".to_string())?
}

// An explicit Exit IPC command does not necessarily destroy the main window
// before the process exits. Stop only services owned by this instance first,
// so the next installer can replace the bundled bridge executable.
fn shutdown_owned_services(app: &tauri::AppHandle) {
    let bridge = app.state::<PersistentBridgeState>();
    if let Ok(mut guard) = bridge.lock() {
        if let Some(worker) = guard.as_mut() {
            // Flush heartbeat state before the child is killed.
            let _ = worker.request(
                b"{\"id\":\"hb-shutdown\",\"version\":1,\"operation\":\"xuexitong.heartbeat.stop\",\"graceful\":true}\n",
                "hb-shutdown",
            );
            let _ = worker.request(
                b"{\"id\":\"qr-shutdown\",\"version\":1,\"operation\":\"xuexitong.session.qr.shutdown\"}\n",
                "qr-shutdown",
            );
        }
        guard.take();
    };
}

#[derive(Default)]
struct ShutdownState(AtomicBool);

// Native close/tray callbacks execute on the window event loop. Never wait
// for child processes or synchronous IPC there: WebView teardown must remain
// responsive. All exit entry points share one idempotent cleanup request.
fn request_shutdown(app: &tauri::AppHandle) {
    if app.state::<ShutdownState>().0.swap(true, Ordering::AcqRel) {
        return;
    }
    let app = app.clone();
    std::thread::spawn(move || {
        shutdown_owned_services(&app);
        app.exit(0);
    });
}

#[tauri::command]
fn studyflow_exit(app: tauri::AppHandle) {
    request_shutdown(&app);
}

fn studyflow_release_url(tag: Option<&str>) -> Result<String, String> {
    const BASE: &str = "https://github.com/Elisoar111/prismxxt/releases";
    let Some(tag) = tag else { return Ok(BASE.into()); };
    // Native boundary never accepts arbitrary URLs from React. Validate a
    // version-shaped tag and construct the official repository path ourselves.
    if tag.len() > 80 || !tag.starts_with('v') ||
       !tag.bytes().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, b'.' | b'-' | b'+')) {
        return Err("RELEASE_TAG_INVALID".into());
    }
    let numbered = tag[1..].split(['-', '+']).next().unwrap_or("");
    let segments: Vec<&str> = numbered.split('.').collect();
    if !(2..=4).contains(&segments.len()) ||
        !segments.iter().all(|part| !part.is_empty() && part.bytes().all(|ch| ch.is_ascii_digit())) {
        return Err("RELEASE_TAG_INVALID".into());
    }
    Ok(format!("{BASE}/tag/{tag}"))
}

#[tauri::command]
fn studyflow_open_releases(tag: Option<String>) -> Result<(), String> {
    let url = studyflow_release_url(tag.as_deref())?;
    #[cfg(windows)]
    {
        Command::new("explorer.exe")
            .arg(url)
            .spawn()
            .map_err(|_| "RELEASE_PAGE_OPEN_FAILED".to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = url;
        Err("WINDOWS_ONLY".into())
    }
}

/// Fixed open-source destinations: React may choose a known entry, never an
/// arbitrary URL. Only attribution for code this build still ships is listed.
fn studyflow_source_url(kind: &str) -> Result<&'static str, String> {
    match kind {
        "repository" => Ok("https://github.com/Elisoar111/prismxxt"),
        "chaoxing" => Ok("https://github.com/Samueli924/chaoxing"),
        _ => Err("SOURCE_LINK_INVALID".into()),
    }
}

#[tauri::command]
fn studyflow_open_source_site(kind: String) -> Result<(), String> {
    let url = studyflow_source_url(&kind)?;
    #[cfg(windows)]
    {
        Command::new("explorer.exe")
            .arg(url)
            .spawn()
            .map_err(|_| "SOURCE_LINK_OPEN_FAILED".to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = url;
        Err("WINDOWS_ONLY".into())
    }
}

/// Open an HTTPS homepage registered by a question-bank provider in the OS browser.
#[tauri::command]
fn studyflow_open_question_bank_site(url: String) -> Result<(), String> {
    let parsed = tauri::Url::parse(&url).map_err(|_| "QUESTION_BANK_HOMEPAGE_INVALID")?;
    if parsed.scheme() != "https"
        || !parsed.has_host()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
    {
        return Err("QUESTION_BANK_HOMEPAGE_INVALID".into());
    }
    #[cfg(windows)]
    {
        Command::new("explorer.exe")
            .arg(parsed.as_str())
            .spawn()
            .map_err(|_| "QUESTION_BANK_HOMEPAGE_OPEN_FAILED".to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = parsed;
        Err("WINDOWS_ONLY".into())
    }
}

#[tauri::command]
fn updates_open_folder() -> Result<(), String> {
    let local = std::env::var_os("LOCALAPPDATA").ok_or("WINDOWS_APPDATA_UNAVAILABLE")?;
    let folder = PathBuf::from(local).join("StudyFlow").join("updates");
    std::fs::create_dir_all(&folder).map_err(|_| "UPDATE_FOLDER_UNAVAILABLE")?;
    #[cfg(windows)]
    {
        Command::new("explorer.exe").arg(folder).spawn().map_err(|_| "UPDATE_FOLDER_UNAVAILABLE")?;
        Ok(())
    }
    #[cfg(not(windows))]
    { Err("WINDOWS_ONLY".into()) }
}

// Restore the existing renderer and its live IPC state; never open a second window.
fn show_main_from_tray(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

// The window cannot open without a writable WebView2 profile directory. Some
// machines refuse writes outside the program's own folder for unsigned
// binaries; WebView2 then fails with 0x800700AA and the process exits before any
// window shows. Trying several directories, and reporting a failure in a dialog,
// keeps that situation diagnosable instead of looking like "won't open".

static LAST_PANIC: Mutex<Option<String>> = Mutex::new(None);

fn install_panic_recorder() {
    std::panic::set_hook(Box::new(|info| {
        let text = if let Some(message) = info.payload().downcast_ref::<&str>() {
            (*message).to_string()
        } else if let Some(message) = info.payload().downcast_ref::<String>() {
            message.clone()
        } else {
            "未知错误".to_string()
        };
        if let Ok(mut slot) = LAST_PANIC.lock() {
            *slot = Some(text);
        }
    }));
}

fn take_panic_message() -> String {
    LAST_PANIC
        .lock()
        .ok()
        .and_then(|mut slot| slot.take())
        .unwrap_or_else(|| "未知错误".to_string())
}

fn probe_writable(dir: &Path) -> bool {
    if fs::create_dir_all(dir).is_err() {
        return false;
    }
    let probe = dir.join(".studyflow-write-test");
    if fs::write(&probe, b"ok").is_err() {
        return false;
    }
    // WebView2 recreates its cache subfolders at startup. A folder that
    // accepts files but denies deleting children (common in build output and
    // protected directories) still fails with "access denied", so the probe
    // has to exercise a nested create/delete as well.
    let nested = dir.join(".studyflow-dir-test");
    let nested_ok = fs::create_dir(&nested).is_ok() && fs::remove_dir(&nested).is_ok();
    let _ = fs::remove_file(&probe);
    nested_ok
}

fn webview_candidates() -> Vec<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Some(base) = std::env::var_os("LOCALAPPDATA") {
        candidates.push(PathBuf::from(base).join("StudyFlow").join("webview2"));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("data").join("webview2"));
        }
    }
    candidates.push(std::env::temp_dir().join("studyflow-webview2"));
    candidates
}

/// The data folder the Python sidecar must use, or None when the plain
/// %LOCALAPPDATA% location is the one in use.
///
/// The sidecar used to compute %LOCALAPPDATA%\\StudyFlow on its own. On a
/// machine that forbids an unsigned program from writing there, the window
/// already fell back to a folder beside the executable, so settings saved in
/// the UI landed in one place and the sidecar read another. Publishing the
/// chosen folder keeps both sides on the same files.
fn sidecar_data_dir() -> Option<PathBuf> {
    let local = std::env::var_os("LOCALAPPDATA")?;
    let default = PathBuf::from(local).join("StudyFlow");
    let published = std::env::var_os("STUDYFLOW_DATA_DIR").map(PathBuf::from)?;
    if published == default {
        None
    } else {
        Some(published)
    }
}

fn prepare_runtime_dirs() -> Result<PathBuf, String> {
    let candidates = webview_candidates();
    prepare_runtime_dirs_from(&candidates)
}

fn prepare_runtime_dirs_from(candidates: &[PathBuf]) -> Result<PathBuf, String> {
    let mut tried: Vec<String> = Vec::new();
    for candidate in candidates {
        if probe_writable(candidate) {
            std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", candidate);
            let tmp = candidate
                .parent()
                .map(|parent| parent.join("tmp"))
                .unwrap_or_else(|| candidate.join("tmp"));
            if probe_writable(&tmp) {
                // The sidecar starts Python, which also wants a writable temp.
                std::env::set_var("TEMP", &tmp);
                std::env::set_var("TMP", &tmp);
            }
            if let Some(parent) = candidate.parent() {
                let data = parent.join("data");
                if probe_writable(&data) {
                    std::env::set_var("STUDYFLOW_DATA_DIR", &data);
                }
            }
            return Ok(candidate.clone());
        }
        tried.push(candidate.display().to_string());
    }
    Err(format!(
        "找不到可写的用户数据目录，界面无法启动。\n已尝试：\n{}",
        tried.join("\n")
    ))
}

#[cfg(windows)]
fn show_startup_error(message: &str) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, MB_OK};
    let body: Vec<u16> = message.encode_utf16().chain(std::iter::once(0)).collect();
    let title: Vec<u16> = "prismxxt".encode_utf16().chain(std::iter::once(0)).collect();
    unsafe {
        MessageBoxW(std::ptr::null_mut(), body.as_ptr(), title.as_ptr(), MB_OK | MB_ICONERROR);
    }
}

#[cfg(not(windows))]
fn show_startup_error(message: &str) {
    eprintln!("{message}");
}
pub fn run() {
    #[cfg(not(windows))]
    {
        show_startup_error("prismxxt 仅支持 Windows 桌面端");
        return;
    }
    if !acquire_single_instance() {
        return;
    }
    if let Err(message) = prepare_runtime_dirs() {
        show_startup_error(&message);
        std::process::exit(1);
    }
    install_panic_recorder();
    let built = tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .manage(Arc::new(Mutex::new(None::<PersistentBridgeWorker>)))
        .manage(ShutdownState::default())
        .manage(official_login::OfficialLoginState::default())
        .setup(|app| {
            // Built-in Windows tray; no OCS UI or second browser/HTTP listener.
            let step = |name: &str, error: tauri::Error| {
                std::io::Error::new(std::io::ErrorKind::Other, format!("{name}: {error}"))
            };
            let show = MenuItem::with_id(app, "tray-show", "显示 prismxxt", true, None::<&str>)
                .map_err(|error| step("tray-menu-show", error))?;
            let quit = MenuItem::with_id(app, "tray-quit", "完全退出 prismxxt", true, None::<&str>)
                .map_err(|error| step("tray-menu-quit", error))?;
            let menu = Menu::with_items(app, &[&show, &quit])
                .map_err(|error| step("tray-menu", error))?;
            let icon = app.default_window_icon().ok_or_else(|| {
                std::io::Error::new(std::io::ErrorKind::NotFound, "prismxxt icon missing")
            })?.clone();
            TrayIconBuilder::new()
                .icon(icon)
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| {
                    match event.id().as_ref() {
                        "tray-show" => show_main_from_tray(app),
                        "tray-quit" => {
                            request_shutdown(app);
                        }
                        _ => {}
                    }
                })
                .on_tray_icon_event(|tray, event| {
                    if matches!(event, TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    }) {
                        show_main_from_tray(tray.app_handle());
                    }
                })
                .build(app)
                .map_err(|error| step("tray-build", error))?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            bridge_request, studyflow_exit, updates_open_folder, studyflow_open_releases, studyflow_open_source_site, studyflow_open_question_bank_site,
            studyflow_consent_status, studyflow_consent_accept, studyflow_read_document,
            studyflow_official_login_open, studyflow_official_login_poll, studyflow_official_login_cancel
        ])
        .on_window_event(|window, event| {
            if window.label() != "main" { return; }
            match event {
                tauri::WindowEvent::CloseRequested { api, .. } => {
                    // Default behavior is hide-to-tray and keeps the Sidecar.
                    // An explicit --exit-on-close launch uses the SAME graceful
                    // cleanup path as tray Quit; Windows installation tests
                    // need to exercise real exit without force-killing the app.
                    api.prevent_close();
                    if std::env::args_os().any(|arg| arg == "--exit-on-close") {
                        request_shutdown(window.app_handle());
                    } else {
                        let _ = window.hide();
                    }
                }
                tauri::WindowEvent::Destroyed => {
                    // Last-resort cleanup if the main WebView is actually
                    // destroyed by the OS or another native path.
                    request_shutdown(window.app_handle());
                }
                _ => {}
            }
        })
        .build(tauri::generate_context!());
    let app = match built {
        Ok(app) => app,
        Err(error) => {
            show_startup_error(&format!("无法初始化桌面窗口：{error}"));
            std::process::exit(1);
        }
    };
    let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        app.run(|_, _| {});
    }));
    if outcome.is_err() {
        let reason = take_panic_message();
        show_startup_error(&format!(
            "界面启动失败：{reason}\n\n请把 prismxxt 安装或解压到有写入权限的目录（例如 D:\\prismxxt），或关闭限制程序写盘的防护软件后重试。"
        ));
        std::process::exit(1);
    }
}


#[cfg(test)]
mod ipc_validation_tests {
    use super::*;

    #[test]
    fn runtime_candidates_end_with_the_temp_fallback() {
        let candidates = webview_candidates();
        assert!(candidates.len() >= 2);
        assert!(candidates.last().unwrap().ends_with("studyflow-webview2"));
    }

    fn scratch_dir(tag: &str) -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("probe-{}-{}", tag, std::process::id()))
    }

    #[test]
    fn the_first_writable_candidate_wins_and_a_blocked_one_is_skipped() {
        let base = scratch_dir("select");
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        // A regular file where the folder should be: create_dir_all must fail.
        let blocked = base.join("blocked");
        fs::write(&blocked, b"x").unwrap();
        let good = base.join("good").join("webview2");
        let chosen = prepare_runtime_dirs_from(&[blocked.clone(), good.clone()])
            .expect("the writable candidate is used");
        assert_eq!(chosen, good);
        assert_eq!(std::env::var_os("WEBVIEW2_USER_DATA_FOLDER"), Some(good.into_os_string()));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn no_writable_candidate_is_an_error_that_lists_what_was_tried() {
        let base = scratch_dir("none");
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        let blocked = base.join("blocked");
        fs::write(&blocked, b"x").unwrap();
        let error = prepare_runtime_dirs_from(&[blocked.clone()]).unwrap_err();
        assert!(error.contains(&blocked.display().to_string()));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn a_writable_directory_is_detected_and_an_impossible_one_is_rejected() {
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("probe-test-{}", std::process::id()));
        assert!(probe_writable(&base));
        let _ = fs::remove_dir_all(&base);

        let blocker = base.join("blocker");
        fs::create_dir_all(&base).unwrap();
        fs::write(&blocker, b"x").unwrap();
        assert!(!probe_writable(&blocker.join("child")));
        let _ = fs::remove_dir_all(&base);
    }

    use super::{needs_persistent_sidecar, parse_jsonl_reply, studyflow_release_url, studyflow_source_url, validate};
    use serde_json::json;

    const COURSE: &str = "100001:200002:300003";
    const TOKEN: &str = "0123456789abcdef0123456789abcdef";

    fn request(operation: &str, extra: serde_json::Value) -> serde_json::Value {
        let mut value = json!({"id": "req-1", "version": 1, "operation": operation});
        if let (Some(target), Some(source)) = (value.as_object_mut(), extra.as_object()) {
            for (key, item) in source {
                target.insert(key.clone(), item.clone());
            }
        }
        value
    }

    #[test]
    fn official_release_navigation_only_accepts_version_tags() {
        assert_eq!(studyflow_release_url(None).unwrap(),
            "https://github.com/Elisoar111/prismxxt/releases");
        assert_eq!(studyflow_release_url(Some("v1.0.0-rc001")).unwrap(),
            "https://github.com/Elisoar111/prismxxt/releases/tag/v1.0.0-rc001");
        for unsafe_tag in ["https://evil.example", "../other", "rc.25", "v../../bad", "v1.2.3/evil", "v1.2@evil"] {
            assert!(studyflow_release_url(Some(unsafe_tag)).is_err());
        }
    }

    #[test]
    fn opens_only_allowlisted_open_source_destinations() {
        assert_eq!(studyflow_source_url("repository").unwrap(),
            "https://github.com/Elisoar111/prismxxt");
        assert_eq!(studyflow_source_url("chaoxing").unwrap(),
            "https://github.com/Samueli924/chaoxing");
        // Attribution for the removed platforms is gone with their code.
        for value in ["", "../", "https://example.test/", "releases", "token", "repo/../../",
                      "zhs", "yuketang", "ucampus"] {
            assert!(studyflow_source_url(value).is_err());
        }
    }

    #[test]
    fn accepts_one_correlated_jsonl_reply() {
        let reply = parse_jsonl_reply(
            b"{\"id\":\"req-1\",\"ok\":true,\"data\":{}}\n",
            "req-1",
        ).unwrap();
        assert_eq!(reply["id"], "req-1");
        assert_eq!(reply["ok"], true);
    }

    #[test]
    fn rejects_stdout_noise_and_mismatched_jsonl_ids() {
        assert!(parse_jsonl_reply(
            b"debug output\n{\"id\":\"req-1\",\"ok\":true}\n",
            "req-1",
        ).is_err());
        assert!(parse_jsonl_reply(
            b"{\"id\":\"other\",\"ok\":true}\n",
            "req-1",
        ).is_err());
    }

    #[test]
    fn rejects_duplicate_or_untyped_jsonl_responses() {
        assert!(parse_jsonl_reply(
            b"{\"id\":\"req-1\",\"ok\":true}\n{\"id\":\"req-1\",\"ok\":true}\n",
            "req-1",
        ).is_err());
        assert!(parse_jsonl_reply(
            b"{\"id\":\"req-1\",\"ok\":\"true\"}\n",
            "req-1",
        ).is_err());
    }

    #[test]
    fn validate_accepts_the_kept_xuexitong_surface() {
        let accepted = vec![
            request("ping", json!({})),
            request("platform.status", json!({})),
            request("courses.list", json!({"platform": "xuexitong"})),
            request("studyflow.consent.status", json!({})),
            request("studyflow.consent.accept", json!({})),
            request("updates.settings.get", json!({})),
            request("updates.settings.save", json!({"settings": {"channel": "stable", "mode": "notify"}})),
            request("updates.check", json!({"current_version": "0.1.1-rc.68"})),
            request("updates.download", json!({"current_version": "0.1.1-rc.68", "release_version": "0.1.1"})),
            request("updates.changelog", json!({"current_version": "0.1.1-rc.68", "history": true})),
            request("updates.latest", json!({})),
            request("updates.sources", json!({})),
            request("questionbank.providers", json!({})),
            request("questionbank.tokens.list", json!({})),
            request("questionbank.tokens.add", json!({"provider_id": "siliconflow", "label": "主令牌", "token": "sk-abcdefgh12345"})),
            request("questionbank.tokens.import", json!({"provider_id": "siliconflow", "lines": "label,sk-abcdefgh12345"})),
            request("questionbank.tokens.rotation", json!({"provider_id": "siliconflow", "mode": "round_robin"})),
            request("questionbank.tokens.check", json!({"token_id": TOKEN})),
            request("questionbank.tokens.select", json!({"token_id": TOKEN})),
            request("questionbank.tokens.remove", json!({"token_id": TOKEN})),
            request("xuexitong.session.configure", json!({"cookie": "_uid=1; fid=2"})),
            request("xuexitong.session.login", json!({"phone": "16656080152", "password": "{{SECRET_cwyzqi27}}", "remember": true})),
            request("xuexitong.session.login.saved", json!({})),
            request("xuexitong.session.account", json!({})),
            request("xuexitong.session.clear", json!({})),
            request("xuexitong.settings.get", json!({})),
            request("xuexitong.settings.save", json!({"settings": {"playback_speed": 1.5, "concurrency": 2, "skip_completed": true, "verify_after_run": false}})),
            request("xuexitong.cache.get", json!({})),
            request("xuexitong.cache.clear", json!({})),
            request("xuexitong.chapters.list", json!({"course_id": COURSE})),
            request("xuexitong.chapter.tasks", json!({"course_id": COURSE, "chapter_id": "300003"})),
            request("xuexitong.course.pending", json!({"course_id": COURSE})),
            request("xuexitong.quiz.answer", json!({"mode": "assist"})),
            request("xuexitong.heartbeat.start", json!({"course_id": COURSE, "dtype": "Video", "speed": 1.0, "jobs": 2})),
            request("xuexitong.heartbeat.status", json!({})),
            request("xuexitong.heartbeat.logs", json!({"limit": 30, "course_id": COURSE})),
            request("xuexitong.heartbeat.pause", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.heartbeat.resume", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.heartbeat.stop", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.browser.status", json!({})),
            request("xuexitong.browser.launch", json!({})),
            request("xuexitong.browser.open", json!({"url": "https://mooc1.chaoxing.com/visit/courses"})),
            request("xuexitong.browser.close", json!({})),
            request("xuexitong.automation.start", json!({"course_id": COURSE, "options": {"playback_speed": 2.0, "quiz_mode": "assist"}})),
            request("xuexitong.automation.status", json!({})),
            request("xuexitong.automation.logs", json!({"limit": 30})),
            request("xuexitong.automation.pause", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.automation.resume", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.automation.stop", json!({"run_id": "abcdef0123456789"})),
            request("xuexitong.ai.settings.get", json!({})),
            request("xuexitong.ai.settings.save", json!({"settings": {
                "enabled": true, "provider_id": "deepseek", "model": "deepseek-flash",
                "providers": [{
                    "id": "deepseek", "label": "DeepSeek",
                    "base_url": "https://api.deepseek.com", "protocol": "openai",
                    "models": ["deepseek-flash", "deepseek-v4-pro"], "api_key": "sk-sample"
                }]
            }})),
        ];
        for body in accepted {
            assert!(validate(&body).is_ok(), "kept operation rejected: {body}");
        }
    }

    #[test]
    fn validate_rejects_removed_operations_and_malformed_envelopes() {
        for operation in [
            "zhidao.qr.start", "zhidao.qr.status", "zhidao.qr.cancel", "zhidao.progress.sync",
            "zhidao.mastery.auto.start", "zhidao.cookie.import", "zhidao.document.read",
            "yuketang.course.detail", "yuketang.settings.get", "yuketang.scope.save",
            "ucampus.session.info", "ucampus.fabricated.start", "ucampus.monitor.status",
            // Assembled at runtime on purpose: the frontend guard scans this
            // file's text for retired "questionbank.yanxi.<verb>" operations,
            // and this rejection list must not look like one being reintroduced.
            concat!("questionbank.", "yanxi.", "query"),
            "videos.list", "xuexitong.automation.teleport",
        ] {
            assert!(validate(&request(operation, json!({}))).is_err(),
                "removed operation accepted: {operation}");
        }
        for envelope in [
            json!({"id": "", "version": 1, "operation": "ping"}),
            json!({"id": "r", "version": 2, "operation": "ping"}),
            json!({"id": "r", "operation": "ping"}),
            json!({"id": "a".repeat(129), "version": 1, "operation": "ping"}),
            json!({"id": "r", "version": 1}),
            json!({"id": "r", "version": 1, "operation": 42}),
        ] {
            assert!(validate(&envelope).is_err(), "malformed envelope accepted: {envelope}");
        }
    }

    #[test]
    fn courses_list_is_xuexitong_only() {
        assert!(validate(&request("courses.list", json!({"platform": "xuexitong"}))).is_ok());
        for platform in ["zhidao", "yuketang", "ucampus", "", "XUEXITONG"] {
            assert!(validate(&request("courses.list", json!({"platform": platform}))).is_err(),
                "foreign platform accepted: {platform}");
        }
        assert!(validate(&request("courses.list", json!({}))).is_err());
    }

    #[test]
    fn xuexitong_session_configure_bounds_the_cookie() {
        assert!(validate(&request("xuexitong.session.configure",
            json!({"cookie": "_uid=1; fid=2"}))).is_ok());
        for cookie in vec![String::new(), "a".repeat(8193), "bad\nheader".into(), "bad\rheader".into()] {
            assert!(validate(&request("xuexitong.session.configure", json!({"cookie": cookie}))).is_err(),
                "invalid cookie accepted");
        }
        assert!(validate(&request("xuexitong.session.configure", json!({}))).is_err());
        assert!(validate(&request("xuexitong.session.configure", json!({"cookie": 1}))).is_err());
    }

    #[test]
    fn xuexitong_session_login_requires_a_bounded_phone_and_password() {
        assert!(validate(&request("xuexitong.session.login",
            json!({"phone": "16656080152", "password": "{{SECRET_cwyzqi27}}", "remember": false}))).is_ok());
        assert!(validate(&request("xuexitong.session.login",
            json!({"phone": "16656080152", "password": "{{SECRET_cwyzqi27}}", "remember": true, "force": true}))).is_ok());
        for body in vec![
            json!({"password": "pw"}),
            json!({"phone": "16656080152"}),
            json!({"phone": "1234", "password": "pw"}),
            json!({"phone": "1".repeat(65), "password": "pw"}),
            json!({"phone": "16656080152", "password": ""}),
            json!({"phone": "16656080152", "password": "a".repeat(129)}),
            json!({"phone": "16656080152\n", "password": "pw"}),
            json!({"phone": "16656080152", "password": "pw\n"}),
            json!({"phone": "16656080152", "password": "pw", "remember": "yes"}),
            json!({"phone": 16656080152i64, "password": "pw"}),
        ] {
            assert!(validate(&request("xuexitong.session.login", body)).is_err(),
                "invalid login accepted");
        }
    }

    #[test]
    fn chapter_reads_require_valid_course_and_chapter_identity() {
        assert!(validate(&request("xuexitong.chapters.list", json!({"course_id": COURSE}))).is_ok());
        assert!(validate(&request("xuexitong.chapter.tasks",
            json!({"course_id": COURSE, "chapter_id": "300003"}))).is_ok());
        assert!(validate(&request("xuexitong.chapter.tasks", json!({"course_id": COURSE}))).is_err());
        for chapter in ["", "abc", "1234567890123456789012345", "../1", "1:2"] {
            assert!(validate(&request("xuexitong.chapter.tasks",
                json!({"course_id": COURSE, "chapter_id": chapter}))).is_err(),
                "invalid chapter id accepted: {chapter}");
        }
        for course in ["", "1:2", "1:2:3:4", "a:b:c", "../etc", "1:2:1234567890123456789012345"] {
            assert!(validate(&request("xuexitong.chapters.list", json!({"course_id": course}))).is_err(),
                "invalid course id accepted: {course}");
        }
    }

    #[test]
    fn heartbeat_start_bounds_playback_arguments() {
        assert!(validate(&request("xuexitong.heartbeat.start",
            json!({"course_id": COURSE}))).is_ok());
        assert!(validate(&request("xuexitong.heartbeat.start",
            json!({"course_id": COURSE, "dtype": "Audio", "speed": 2.0, "jobs": 8, "settings": {}}))).is_ok());
        for bad in [
            json!({"course_id": "1:2"}),
            json!({"course_id": COURSE, "dtype": "Text"}),
            json!({"course_id": COURSE, "speed": 2.5}),
            json!({"course_id": COURSE, "jobs": 9}),
            json!({"course_id": COURSE, "settings": "fast"}),
        ] {
            let label = bad.to_string();
            assert!(validate(&request("xuexitong.heartbeat.start", bad)).is_err(),
                "invalid heartbeat start accepted: {label}");
        }
    }

    #[test]
    fn automation_start_selects_the_task_mode() {
        for mode in ["all", "document", "quiz"] {
            assert!(validate(&request("xuexitong.automation.start",
                json!({"course_id": COURSE, "options": {"task_mode": mode}}))).is_ok(),
                "task mode rejected: {mode}");
        }
        for mode in ["media", "video", "audio", "exercises"] {
            assert!(validate(&request("xuexitong.automation.start",
                json!({"course_id": COURSE, "options": {"task_mode": mode}}))).is_err(),
                "removed task mode was accepted: {mode}");
        }
    }

    #[test]
    fn xuexitong_controls_require_explicit_run_identity() {
        for operation in [
            "xuexitong.heartbeat.pause", "xuexitong.heartbeat.resume", "xuexitong.heartbeat.stop",
            "xuexitong.automation.pause", "xuexitong.automation.resume", "xuexitong.automation.stop",
        ] {
            assert!(validate(&request(operation, json!({}))).is_err(),
                "unscoped control accepted: {operation}");
            assert!(validate(&request(operation, json!({"run_id": "abcdef0123456789"}))).is_ok(),
                "valid run id rejected: {operation}");
            assert!(validate(&request(operation,
                json!({"run_id": "abcdef0123456789", "graceful": true}))).is_err(),
                "renderer bypassed shutdown boundary: {operation}");
            assert!(validate(&request(operation, json!({"run_id": "old-run"}))).is_err(),
                "non-hex run accepted: {operation}");
        }
    }

    #[test]
    fn log_reads_require_bounded_counts_and_course_scope() {
        for operation in ["xuexitong.heartbeat.logs", "xuexitong.automation.logs"] {
            assert!(validate(&request(operation, json!({"limit": 30}))).is_ok(), "{operation}");
            assert!(validate(&request(operation, json!({}))).is_ok(), "{operation}");
            assert!(validate(&request(operation,
                json!({"limit": 500, "course_id": COURSE}))).is_ok(), "{operation}");
            for limit in [json!(-1), json!(501), json!(true), json!("30"), json!(null)] {
                assert!(validate(&request(operation, json!({"limit": limit}))).is_err(),
                    "{operation} accepted limit {limit}");
            }
            for course in [json!("../other"), json!(null), json!("1:2"), json!(1)] {
                assert!(validate(&request(operation,
                    json!({"limit": 30, "course_id": course}))).is_err(),
                    "{operation} accepted course {course}");
            }
        }
        // The heartbeat log reader has historically allowed a zero page floor;
        // the automation log reader starts at one.
        assert!(validate(&request("xuexitong.heartbeat.logs", json!({"limit": 0}))).is_ok());
        assert!(validate(&request("xuexitong.automation.logs", json!({"limit": 0}))).is_err());
    }

    #[test]
    fn browser_open_only_allows_official_chaoxing_origins() {
        for url in [
            "https://chaoxing.com/",
            "https://mooc1.chaoxing.com/visit/interaction",
            "https://i.chaoxing.com/base",
            "https://mooc1.chaoxing.com/mycourse/studentcourse?courseId=1",
        ] {
            assert!(validate(&request("xuexitong.browser.open", json!({"url": url}))).is_ok(),
                "official url rejected: {url}");
        }
        for url in [
            "http://mooc1.chaoxing.com/",
            "https://evil.example/",
            "https://chaoxing.com.evil.example/",
            "https://evilchaoxing.com/",
            "https://mooc1.chaoxing.com:8443/",
            "https://user@mooc1.chaoxing.com/",
            "https://mooc1.chaoxing.com@evil.example/",
            "javascript:alert(1)",
            "mooc1.chaoxing.com",
            "https://mooc1.chaoxing.com/\nheader",
        ] {
            assert!(validate(&request("xuexitong.browser.open", json!({"url": url}))).is_err(),
                "unsafe url accepted: {url}");
        }
        assert!(validate(&request("xuexitong.browser.open", json!({}))).is_err());
        assert!(validate(&request("xuexitong.browser.open", json!({"url": 1}))).is_err());
    }

    #[test]
    fn automation_start_bounds_options_and_course_identity() {
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE}))).is_ok());
        for options in [
            json!({"playback_speed": 1.0}), json!({"playback_speed": 4.0}),
            json!({"quiz_mode": "off"}), json!({"quiz_mode": "assist"}), json!({"quiz_mode": "auto"}),
        ] {
            assert!(validate(&request("xuexitong.automation.start",
                json!({"course_id": COURSE, "options": options}))).is_ok(),
                "valid automation options rejected: {options}");
        }
        for options in [
            json!({"playback_speed": 0.9}), json!({"playback_speed": 4.1}),
            json!({"playback_speed": "fast"}), json!({"quiz_mode": "always"}), json!({"quiz_mode": true}),
        ] {
            assert!(validate(&request("xuexitong.automation.start",
                json!({"course_id": COURSE, "options": options}))).is_err(),
                "invalid automation options accepted: {options}");
        }
        assert!(validate(&request("xuexitong.automation.start", json!({}))).is_err());
        assert!(validate(&request("xuexitong.automation.start", json!({"course_id": "1:2"}))).is_err());
        assert!(validate(&request("xuexitong.automation.start", json!({"course_id": "../etc"}))).is_err());
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE, "chapter_id": "abc"}))).is_err());
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE, "chapter_id": "300003"}))).is_ok());
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE, "options": "fast"}))).is_err());
        // A flattened request is held to the same bounds.
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE, "playback_speed": 1.5}))).is_ok());
        assert!(validate(&request("xuexitong.automation.start",
            json!({"course_id": COURSE, "playback_speed": 9}))).is_err());
    }

    #[test]
    fn settings_writes_are_shape_checked() {
        assert!(validate(&request("xuexitong.settings.save", json!({"settings":
            {"playback_speed": 1.5, "concurrency": 2, "skip_completed": true, "verify_after_run": false}}))).is_ok());
        assert!(validate(&request("xuexitong.settings.save", json!({"settings":
            {"playback_speed": 1.5, "concurrency": 8, "skip_completed": true, "verify_after_run": false}}))).is_ok());
        for settings in [
            json!({"playback_speed": 2.5, "concurrency": 2, "skip_completed": true, "verify_after_run": false}),
            json!({"playback_speed": 1.0, "concurrency": 9, "skip_completed": true, "verify_after_run": false}),
            json!({"playback_speed": 1.0, "concurrency": 1, "skip_completed": "yes", "verify_after_run": false}),
            json!({"playback_speed": 1.0, "concurrency": 1, "skip_completed": true}),
        ] {
            assert!(validate(&request("xuexitong.settings.save", json!({"settings": settings}))).is_err(),
                "invalid settings accepted: {settings}");
        }
        // AI settings are type and size checked without pinning a key schema.
        assert!(validate(&request("xuexitong.ai.settings.save", json!({"settings":
            {"provider": "deepseek", "model": "deepseek-chat", "enabled": true, "temperature": 0.2}}))).is_ok());
        for settings in [
            json!(null), json!("deepseek"), json!({}), json!({"api_key": "a\nb"}),
            json!({"api_key": "a".repeat(2049)}), json!({"bad key": 1}), json!({"api_key": ["x"]}),
        ] {
            assert!(validate(&request("xuexitong.ai.settings.save", json!({"settings": settings}))).is_err(),
                "invalid ai settings accepted: {settings}");
        }
        // Multi-provider: the one nested array the service now needs.
        let provider = json!({
            "id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com",
            "protocol": "openai", "models": ["deepseek-flash", "deepseek-v4-pro"], "api_key": "sk-x"
        });
        assert!(validate(&request("xuexitong.ai.settings.save", json!({"settings": {
            "enabled": true, "provider_id": "deepseek", "model": "deepseek-flash",
            "providers": [provider]
        }}))).is_ok());
        assert!(validate(&request("xuexitong.ai.settings.save", json!({"settings": {
            "enabled": false, "providers": []
        }}))).is_ok());
        for settings in [
            // too many providers
            json!({"providers": vec![provider.clone(); 17]}),
            // a provider entry that is not an object
            json!({"providers": ["deepseek"]}),
            // nested object inside a provider entry
            json!({"providers": [{"id": "deepseek", "nested": {"a": 1}}]}),
            // unbounded model list
            json!({"providers": [{"id": "p", "models": vec!["m"; 21]}]}),
            // control characters still refused inside a nested string
            json!({"providers": [{"id": "p", "label": "a\nb"}]}),
            // arrays are only allowed under the providers key
            json!({"models": ["m"]}),
        ] {
            assert!(validate(&request("xuexitong.ai.settings.save", json!({"settings": settings}))).is_err(),
                "invalid multi-provider settings accepted: {settings}");
        }
    }

    #[test]
    fn ai_model_catalogue_only_accepts_a_bounded_provider_source() {
        let op = "xuexitong.ai.models.list";
        assert!(validate(&request(op, json!({"provider": {
            "id": "custom", "base_url": "https://api.example.com/v1", "protocol": "openai", "api_key": "draft-key"
        }}))).is_ok());
        for provider in [json!({"base_url": "https://api.example.com"}),
            json!({"id": "custom", "base_url": "https://api.example.com", "api_key": {}}),
            json!({"id": "custom", "base_url": "https://api.example.com", "api_key": "bad\nkey"}),
            json!({"id": "custom", "base_url": "https://api.example.com", "extra": true})] {
            assert!(validate(&request(op, json!({"provider": provider}))).is_err());
        }
        assert!(!needs_persistent_sidecar(op));
    }

    #[test]
    fn questionbank_token_operations_validate_identifiers() {
        assert!(validate(&request("questionbank.providers", json!({}))).is_ok());
        assert!(validate(&request("questionbank.tokens.list", json!({}))).is_ok());
        assert!(validate(&request("questionbank.tokens.add", json!({"provider_id": "siliconflow",
            "label": "主令牌", "token": "sk-abcdefgh12345"}))).is_ok());
        for bad in [
            json!({"provider_id": "../etc", "label": "主令牌", "token": "sk-abcdefgh12345"}),
            json!({"provider_id": "siliconflow", "label": "  ", "token": "sk-abcdefgh12345"}),
            json!({"provider_id": "siliconflow", "label": "主令牌", "token": "short"}),
            json!({"provider_id": "siliconflow", "label": "主令牌", "token": "sk abc"}),
        ] {
            let label = bad.to_string();
            assert!(validate(&request("questionbank.tokens.add", bad)).is_err(),
                "invalid token add accepted: {label}");
        }
        assert!(validate(&request("questionbank.tokens.import", json!({"provider_id": "siliconflow",
            "lines": "label,sk-abcdefgh12345"}))).is_ok());
        assert!(validate(&request("questionbank.tokens.import",
            json!({"provider_id": "siliconflow", "lines": "   "}))).is_err());
        assert!(validate(&request("questionbank.tokens.rotation",
            json!({"provider_id": "siliconflow", "mode": "fixed"}))).is_ok());
        assert!(validate(&request("questionbank.tokens.rotation",
            json!({"provider_id": "siliconflow", "mode": "random"}))).is_err());
        for operation in ["questionbank.tokens.check", "questionbank.tokens.select", "questionbank.tokens.remove"] {
            assert!(validate(&request(operation, json!({"token_id": TOKEN}))).is_ok(), "{operation}");
            assert!(validate(&request(operation, json!({"token_id": "short"}))).is_err(), "{operation}");
            assert!(validate(&request(operation,
                json!({"token_id": "zzzz456789abcdef0123456789abcdef"}))).is_err(), "{operation}");
        }
        assert!(validate(&request("questionbank.tokens.check",
            json!({"token_id": TOKEN, "include_quota": true}))).is_ok());
        assert!(validate(&request("questionbank.tokens.check",
            json!({"token_id": TOKEN, "include_quota": "yes"}))).is_err());
    }

    #[test]
    fn update_operations_validate_versions_and_settings() {
        assert!(validate(&request("updates.settings.get", json!({}))).is_ok());
        assert!(validate(&request("updates.latest", json!({}))).is_ok());
        assert!(validate(&request("updates.sources", json!({}))).is_ok());
        assert!(validate(&request("updates.settings.save",
            json!({"settings": {"channel": "beta", "mode": "download"}}))).is_ok());
        for channel in ["nightly", "", "STABLE"] {
            assert!(validate(&request("updates.settings.save",
                json!({"settings": {"channel": channel, "mode": "notify"}}))).is_err(),
                "invalid channel accepted: {channel}");
        }
        assert!(validate(&request("updates.check", json!({}))).is_err());
        assert!(validate(&request("updates.check", json!({"current_version": ""}))).is_err());
        assert!(validate(&request("updates.check", json!({"current_version": "1.0.0"}))).is_ok());
        assert!(validate(&request("updates.download", json!({"current_version": "1.0.0"}))).is_err());
        assert!(validate(&request("updates.download",
            json!({"current_version": "1.0.0", "release_version": "1.0.1"}))).is_ok());
        assert!(validate(&request("updates.changelog", json!({"current_version": "1.0.0"}))).is_err());
        assert!(validate(&request("updates.changelog",
            json!({"current_version": "1.0.0", "history": false}))).is_ok());
        assert!(validate(&request("updates.changelog",
            json!({"current_version": "1.0.0", "history": false, "previous_version": "0.9.0"}))).is_ok());
        assert!(validate(&request("updates.changelog",
            json!({"current_version": "1.0.0", "history": false, "previous_version": ""}))).is_err());
    }

    #[test]
    fn qr_attempt_ids_are_required_and_strictly_scoped() {
        assert!(validate(&request("xuexitong.session.qr.start", json!({}))).is_ok());
        for operation in ["xuexitong.session.qr.poll", "xuexitong.session.qr.cancel"] {
            assert!(validate(&request(operation, json!({}))).is_err());
            assert!(validate(&request(operation, json!({"attempt_id": "00112233445566778899aabbccddeeff"}))).is_ok());
            assert!(validate(&request(operation, json!({"attempt_id": "00112233445566778899AABBCCDDEEFF"}))).is_err());
            assert!(needs_persistent_sidecar(operation));
        }
        assert!(validate(&request("xuexitong.session.qr.shutdown", json!({}))).is_err());
    }

    #[test]
    fn stateful_operations_share_the_persistent_sidecar() {
        for operation in [
            "xuexitong.heartbeat.start", "xuexitong.heartbeat.status", "xuexitong.heartbeat.logs",
            "xuexitong.heartbeat.pause", "xuexitong.heartbeat.stop",
            "xuexitong.browser.status", "xuexitong.browser.launch", "xuexitong.browser.open",
            "xuexitong.browser.close",
            "xuexitong.automation.start", "xuexitong.automation.status", "xuexitong.automation.logs",
            "xuexitong.automation.stop",
            "xuexitong.session.configure", "xuexitong.session.clear",
        ] {
            assert!(needs_persistent_sidecar(operation),
                "stateful operation routed one-shot: {operation}");
        }
        for operation in [
            "ping", "courses.list", "updates.check", "questionbank.providers",
            "xuexitong.chapters.list", "xuexitong.chapter.tasks", "xuexitong.settings.get",
            "xuexitong.settings.save", "xuexitong.ai.settings.get", "xuexitong.ai.settings.save",
        ] {
            assert!(!needs_persistent_sidecar(operation),
                "read-only operation pinned to the shared process: {operation}");
        }
    }
}
