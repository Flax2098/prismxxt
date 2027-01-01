//! Official login runs in an app-owned private WebView2 window, never Edge.exe.
use crate::{bridge_binary, PersistentBridgeState, PersistentBridgeWorker};
use serde_json::{json, Value};
use std::sync::{atomic::{AtomicU64, Ordering}, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const LOGIN_URL: &str = "https://passport2.chaoxing.com/login?fid=&refer=https%3A%2F%2Fi.chaoxing.com%2Fbase%3Fws%3D1";
const PERSONAL: &str = "https://i.chaoxing.com/base?ws=1";
const SCOPES: &[&str] = &[
    PERSONAL, "https://passport2.chaoxing.com/login", "https://i.chaoxing.com/",
    "https://mooc1.chaoxing.com/visit/courses", "https://mooc1.chaoxing.com/mooc-ans/mycourse/stu",
    "https://mooc1.chaoxing.com/mooc-ans/mycourse/studentstudy",
    "https://mooc1-1.chaoxing.com/mooc-ans/visit/stucoursemiddle",
    "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/interaction",
];
const MAX_SECONDS: u64 = 600;
const WINDOW_ERROR: &str = "XUEXITONG_NATIVE_WINDOW_FAILED";

struct Attempt { label: String, since: Instant, closing: bool, verification_failures: u8 }

#[derive(Default)]
pub(crate) struct OfficialLoginState {
    current: Mutex<Option<Attempt>>,
    next: AtomicU64,
}

fn allow_navigation(url: &Url) -> bool {
    url.scheme() == "https" && url.username().is_empty() && url.password().is_none()
        && url.port_or_known_default() == Some(443)
        && matches!(url.host_str(), Some("passport2.chaoxing.com" | "i.chaoxing.com"))
}

fn personal_destination(url: &Url) -> bool {
    allow_navigation(url) && url.host_str() == Some("i.chaoxing.com")
        && matches!(url.path(), "/" | "/base" | "/space/index")
}

fn trusted_main(caller: &WebviewWindow) -> Result<(), String> {
    if caller.label() == "main" { Ok(()) } else { Err("Operation not permitted".into()) }
}

#[tauri::command]
pub(crate) async fn studyflow_official_login_open(caller: WebviewWindow) -> Result<Value, String> {
    trusted_main(&caller)?;
    let app = caller.app_handle();
    if crate::studyflow_consent_status()?["accepted"] != true { return Err("CONSENT_REQUIRED".into()); }
    let state = app.state::<OfficialLoginState>();
    let mut current = state.current.lock().map_err(|_| WINDOW_ERROR)?;
    if let Some(attempt) = current.as_ref() {
        if let Some(old) = app.get_webview_window(&attempt.label) {
            if !attempt.closing { let _ = old.set_focus(); }
            return Err("XUEXITONG_NATIVE_ALREADY_OPEN".into());
        }
        *current = None;
    }
    let label = format!("xuexitong-official-{}", state.next.fetch_add(1, Ordering::Relaxed));
    let url = Url::parse(LOGIN_URL).map_err(|_| WINDOW_ERROR)?;
    let builder = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url))
        .title("prismxxt · 学习通官方登录")
        .inner_size(980.0, 690.0).min_inner_size(540.0, 500.0)
        .center().skip_taskbar(true).incognito(true).devtools(false)
        .disable_drag_drop_handler()
        .on_navigation(allow_navigation)
        .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
        .on_download(|_, _| false);
    let window = builder.parent(&caller).map_err(|_| WINDOW_ERROR)?
        .build().map_err(|_| WINDOW_ERROR)?;
    let _ = window.set_focus();
    *current = Some(Attempt { label: label.clone(), since: Instant::now(), closing: false, verification_failures: 0 });
    Ok(json!({"attempt_id": label}))
}

// Wry exposes Cookie::domain(), which strips a leading dot. A cookie returned
// by WebView2 for a strict subdomain cannot be host-only to its parent. When
// queried host equals the cookie domain, preserve the narrower host-only scope.
fn cookie_scope(domain: &str, queried_host: &str) -> Option<String> {
    let domain = domain.strip_prefix('.').unwrap_or(domain);
    if domain != "chaoxing.com" && !domain.ends_with(".chaoxing.com") { return None; }
    if domain == queried_host {
        Some(domain.to_owned())
    } else if queried_host.strip_suffix(domain).is_some_and(|prefix| prefix.ends_with('.')) {
        Some(format!(".{domain}"))
    } else {
        None
    }
}

fn read_cookies(window: &WebviewWindow) -> Result<Option<Vec<Value>>, String> {
    let mut records = Vec::new();
    for (index, scope) in SCOPES.iter().enumerate() {
        let url = Url::parse(scope).map_err(|_| WINDOW_ERROR)?;
        let host = url.host_str().ok_or(WINDOW_ERROR)?.to_owned();
        let cookies = window.cookies_for_url(url).map_err(|_| WINDOW_ERROR)?;
        if index == 0 && !cookies.iter().any(|c| matches!(c.name(), "_uid" | "UID")
                && !c.value().is_empty() && c.value().bytes().all(|b| b.is_ascii_digit())) {
            return Ok(None);
        }
        for cookie in cookies {
            let (Some(domain), Some(path)) = (cookie.domain().and_then(|domain| cookie_scope(domain, &host)), cookie.path()) else { continue; };
            let expires = cookie.expires_datetime().map(|t| t.unix_timestamp());
            let mut record = json!({"name":cookie.name(), "value":cookie.value(), "domain":domain,
                "path":path, "secure":cookie.secure().unwrap_or(false),
                "httpOnly":cookie.http_only().unwrap_or(false), "session":expires.is_none()});
            if let Some(expires) = expires { record["expires"] = json!(expires); }
            if let Some(site) = cookie.same_site() { record["sameSite"] = json!(site.to_string()); }
            if !records.contains(&record) { records.push(record); }
            if records.len() > 256 { return Err("XUEXITONG_NATIVE_COOKIES_UNAVAILABLE".into()); }
        }
    }
    Ok(Some(records))
}

fn read_cookies_retry(window: &WebviewWindow) -> Result<Option<Vec<Value>>, String> {
    // WebView2 may update the redirect URL before its cookie store is flushed.
    // Give the QR login redirect a short bounded settling window.
    for attempt in 0..8 {
        if let Some(cookies) = read_cookies(window)? {
            return Ok(Some(cookies));
        }
        if attempt < 7 { std::thread::sleep(Duration::from_millis(150)); }
    }
    Ok(None)
}

const PROFILE_PROJECTION: &str = r#"(() => {
  if (location.origin !== 'https://i.chaoxing.com' ||
      !['/', '/base', '/space/index'].includes(location.pathname) ||
      document.readyState !== 'complete' ||
      document.querySelector('#phone, #pwd, form[action*="passport2.chaoxing.com"]')) return null;
  const projection = document.createElement('div');
  const copy = (element, attributes, text = false) => {
    const node = document.createElement(element.localName === 'img' ? 'img' :
      element.localName === 'input' ? 'input' : 'span');
    for (const attr of attributes) {
      const val = element.getAttribute(attr);
      if (val !== null && val.length <= 512) node.setAttribute(attr, val);
    }
    if (text) node.textContent = (element.textContent || '').trim().slice(0, 80);
    projection.appendChild(node);
  };
  for (const item of [...document.querySelectorAll('input[type=hidden][name=_uid],input[type=hidden][id=puid]')].slice(0, 8))
    copy(item, ['id','name','type','value']);
  for (const item of [...document.querySelectorAll('img.head-img,img.icon-head,#headerUserHead img,.user-head img,.user-photo img')].slice(0, 8)) {
    copy(item, ['src','data-src','data-original']);
    projection.lastElementChild.className = 'head-img';
  }
  const name = [...document.querySelectorAll('#headerUserName,#nickname,.nickname,.nick-name,.nickName,.personal-name,.personalName,.head-name,.user-name,.userName,.user-info .name,.userInfo .name,.personal-info .name')]
    .find(el => !el.hidden && el.getAttribute('aria-hidden') !== 'true' && el.getClientRects().length && (el.textContent || '').trim());
  if (name) {
    copy(name, [], true);
    projection.lastElementChild.className = 'nickname';
  }
  const html = projection.innerHTML;
  return html.length <= 16384 ? {url: location.origin + location.pathname, html} : null;
})()"#;

fn profile_view(window: &WebviewWindow) -> Option<Value> {
    let (tx, rx) = std::sync::mpsc::sync_channel(1);
    window.eval_with_callback(PROFILE_PROJECTION, move |result| { let _ = tx.try_send(result); }).ok()?;
    let result = rx.recv_timeout(Duration::from_secs(2)).ok()?;
    if result.len() > 65_536 { return None; }
    let view: Value = serde_json::from_str(&result).ok()?;
    let from_dom = Url::parse(view.get("url")?.as_str()?).ok()?;
    let current = window.url().ok()?;
    (personal_destination(&from_dom) && personal_destination(&current) && from_dom.path() == current.path())
        .then_some(view)
}

fn accept(app: &AppHandle, cookies: Vec<Value>, view: Option<Value>) -> Result<Value, String> {
    let mut message = serde_json::to_vec(&json!({"id":"official-login", "version":1,
        "operation":"xuexitong.session.native.accept", "cookies":cookies,"view":view}))
        .map_err(|_| WINDOW_ERROR)?;
    if message.len() > 120_000 { return Err("XUEXITONG_NATIVE_VERIFY_FAILED".into()); }
    message.push(b'\n');
    let binary = bridge_binary(app)?;
    let shared = app.state::<PersistentBridgeState>();
    let mut slot = shared.lock().map_err(|_| WINDOW_ERROR)?;
    if slot.is_none() { *slot = Some(PersistentBridgeWorker::start(&binary)?); }
    let reply = slot.as_mut().ok_or(WINDOW_ERROR)?.request(&message, "official-login");
    if reply.is_err() { *slot = None; }
    let reply = reply?;
    if reply["ok"] == true { Ok(reply["data"].clone()) }
    else { Err(reply["error"].as_str().unwrap_or("XUEXITONG_NATIVE_VERIFY_FAILED").to_owned()) }
}

fn poll(app: &AppHandle, attempt_id: &str) -> Result<Value, String> {
    let state = app.state::<OfficialLoginState>();
    let mut current = state.current.lock().map_err(|_| WINDOW_ERROR)?;
    let Some(attempt) = current.as_mut().filter(|attempt| attempt.label == attempt_id && !attempt.closing) else {
        return Ok(json!({"state":"closed"}));
    };
    let Some(window) = app.get_webview_window(attempt_id) else {
        *current = None;
        return Ok(json!({"state":"closed"}));
    };
    if attempt.since.elapsed() >= Duration::from_secs(MAX_SECONDS) {
        attempt.closing = true;
        let _ = window.close();
        return Ok(json!({"state":"closed"}));
    }
    // The QR page can show the user's avatar and "scan succeeded" message
    // while the WebView is still on passport2.chaoxing.com. Waiting for the
    // URL to become i.chaoxing.com first caused a valid scan to stay pending.
    // The cookie set itself is the handoff signal, and accept() performs the
    // server-side profile verification before persisting it.
    let Some(cookies) = read_cookies_retry(&window)? else { return Ok(json!({"state":"pending"})); };
    let view = profile_view(&window);
    let account = match accept(app, cookies, view) {
        Ok(account) => account,
        Err(code) if matches!(code.as_str(), "XUEXITONG_NATIVE_VERIFY_FAILED" | "XUEXITONG_NATIVE_COOKIES_UNAVAILABLE") && attempt.verification_failures < 5 => {
            attempt.verification_failures += 1;
            return Ok(json!({"state":"pending", "stage":"scanned"}));
        }
        Err(code) => return Err(code),
    };
    attempt.closing = true;
    let _ = window.close();
    Ok(json!({"state":"confirmed", "account":account}))
}

#[tauri::command]
pub(crate) async fn studyflow_official_login_poll(caller: WebviewWindow, attempt_id: String) -> Result<Value, String> {
    trusted_main(&caller)?;
    let app = caller.app_handle().clone();
    tauri::async_runtime::spawn_blocking(move || poll(&app, &attempt_id))
        .await.map_err(|_| WINDOW_ERROR)?
}

#[tauri::command]
pub(crate) async fn studyflow_official_login_cancel(caller: WebviewWindow, attempt_id: String) -> Result<(), String> {
    trusted_main(&caller)?;
    let app = caller.app_handle();
    let state = app.state::<OfficialLoginState>();
    let mut current = state.current.lock().map_err(|_| WINDOW_ERROR)?;
    if let Some(attempt) = current.as_mut().filter(|old| old.label == attempt_id && !old.closing) {
        attempt.closing = true;
        if let Some(window) = app.get_webview_window(&attempt_id) { let _ = window.close(); }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn native_cookie_domain_is_recovered_using_only_matching_browser_queries() {
        assert_eq!(cookie_scope("chaoxing.com", "i.chaoxing.com").as_deref(), Some(".chaoxing.com"));
        assert_eq!(cookie_scope(".chaoxing.com", "mooc2-ans.chaoxing.com").as_deref(), Some(".chaoxing.com"));
        assert_eq!(cookie_scope("i.chaoxing.com", "i.chaoxing.com").as_deref(), Some("i.chaoxing.com"));
        assert_eq!(cookie_scope("mooc1.chaoxing.com", "i.chaoxing.com"), None);
        assert_eq!(cookie_scope("chaoxing.com", "notchaoxing.com"), None);
        assert_eq!(cookie_scope("i.chaoxing.com.example.org", "i.chaoxing.com.example.org"), None);
    }

    #[test]
    fn only_two_official_https_navigation_hosts() {
        assert!(allow_navigation(&Url::parse(LOGIN_URL).unwrap()));
        assert!(personal_destination(&Url::parse(PERSONAL).unwrap()));
        assert!(!personal_destination(&Url::parse(LOGIN_URL).unwrap()));
        for address in ["http://i.chaoxing.com/", "https://i.chaoxing.com.evil.test/", "https://i.chaoxing.com:444/",
                        "https://user@i.chaoxing.com/", "https://photo.chaoxing.com/", "about:blank"] {
            assert!(!allow_navigation(&Url::parse(address).unwrap()), "{address}");
        }
    }
}
