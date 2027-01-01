import {invoke} from "@tauri-apps/api/core";
import type {Platform, PlatformState, Course} from "./types";

function cleanDisplayText(value: unknown): string {
  return String(value ?? "")
    .replace(/<[^>]{1,512}>/g, "")
    .replace(/^(?:(?:\/?(?:font|span|strong|em|b|i|div|p)\b[^>]{0,512}>)+\s*)+/i, "")
    .replace(/^(?:font\s+color\s*=\s*["']?[A-Za-z0-9_-]+["']?\s*[>:]\s*)+/i, "")
    .replace(/\s+/g, " ").trim();
}

function cleanCourseTitle(value: unknown): string {
  return cleanDisplayText(value).replace(/^(?:course(?:[_\s-]*name)?|课程(?:名称|名))\s*[:：=]\s*/i, "").trim();
}

export type BridgeRequest =
  | {id: string; version: 1; operation: "updates.latest" | "updates.sources"}
  | {id: string; version: 1; operation: "updates.settings.get"}
  | {id: string; version: 1; operation: "updates.settings.save"; settings: UpdateSettings}
  | {id: string; version: 1; operation: "updates.check"; current_version: string}
  | {id: string; version: 1; operation: "updates.download"; current_version: string; release_version: string}
  | {id: string; version: 1; operation: "updates.changelog"; current_version: string; previous_version?: string; history: boolean}
  | {id: string; version: 1; operation: "questionbank.providers" | "questionbank.tokens.list"}
  | {id: string; version: 1; operation: "questionbank.tokens.add"; provider_id:string; label:string; token:string}
  | {id: string; version: 1; operation: "questionbank.tokens.import"; provider_id:string; lines:string}
  | {id: string; version: 1; operation: "questionbank.tokens.rotation"; provider_id:string; mode:"fixed"|"round_robin"}
  | {id: string; version: 1; operation: "questionbank.tokens.check"; token_id:string; include_quota:boolean}
  | {id: string; version: 1; operation: "questionbank.tokens.select" | "questionbank.tokens.remove"; token_id:string}
  | {id: string; version: 1; operation: "questionbank.query"; provider_id:string; question:QuestionBankQuestion; token_id?:string}
  | {id: string; version: 1; operation: "ping"}
  | {id: string; version: 1; operation: "platform.status"}
  | {id: string; version: 1; operation: "courses.list"; platform: Platform; refresh?: boolean}
  | {id: string; version: 1; operation: "xuexitong.session.configure"; cookie: string}
  | {id: string; version: 1; operation: "xuexitong.session.clear"}
  | {id:string;version:1;operation:"xuexitong.session.login";phone:string;password:string;
     remember?:boolean;force?:boolean}
  | {id:string;version:1;operation:"xuexitong.session.login.saved"}
  | {id:string;version:1;operation:"xuexitong.session.account"}
  | {id:string;version:1;operation:"xuexitong.session.profile";refresh?:boolean}
  | {id:string;version:1;operation:"xuexitong.session.qr.start"}
  | {id:string;version:1;operation:"xuexitong.session.qr.poll"|"xuexitong.session.qr.cancel";attempt_id:string}
  | {id: string; version: 1; operation: "xuexitong.settings.get"}
  | {id: string; version: 1; operation: "xuexitong.settings.save"; settings: XuexitongSettings}
  | {id: string; version: 1; operation: "xuexitong.cache.get" | "xuexitong.cache.clear"}
  | {id: string; version: 1; operation: "xuexitong.cleanup.status"; course_id:string}
  | {id: string; version: 1; operation: "xuexitong.chapter.tasks"; course_id: string; chapter_id: string}
  | {id: string; version: 1; operation: "xuexitong.course.pending"; course_id: string}
  | {id: string; version: 1; operation: "xuexitong.chapters.list"; course_id: string}
  | {id:string;version:1;operation:"xuexitong.browser.status"}
  | {id:string;version:1;operation:"xuexitong.browser.launch";url?:string}
  | {id:string;version:1;operation:"xuexitong.browser.open";url:string}
  | {id:string;version:1;operation:"xuexitong.browser.close"}
  | {id:string;version:1;operation:"xuexitong.browser.login_check"}
  | {id:string;version:1;operation:"xuexitong.automation.start";course_id?:string;
     chapter_id?:string;options?:XuexitongAutomationOptions}
  | {id:string;version:1;operation:"xuexitong.quiz.answer";mode?:"assist"|"auto"}
  | {id:string;version:1;operation:"xuexitong.automation.status"}
  | {id:string;version:1;operation:"xuexitong.automation.pause";run_id?:string}
  | {id:string;version:1;operation:"xuexitong.automation.resume";run_id?:string}
  | {id:string;version:1;operation:"xuexitong.automation.stop";run_id?:string}
  | {id:string;version:1;operation:"xuexitong.automation.logs";limit?:number}
  | {id:string;version:1;operation:"xuexitong.ai.settings.get"}
  | {id:string;version:1;operation:"xuexitong.ai.settings.save";settings:XuexitongAiSettingsInput}
  | {id:string;version:1;operation:"xuexitong.ai.models.list";provider:XuexitongAiModelSource}
  | {id:string;version:1;operation:"xuexitong.ai.test";provider:XuexitongAiTestSource}
  | {id: string; version: 1; operation: "studyflow.consent.status" | "studyflow.consent.accept"}
  | {id:string;version:1;operation:"xuexitong.heartbeat.start";course_id:string;
     speed?:number;jobs?:number;instant_complete?:boolean;settings?:XuexitongSettings;
     heartbeat_interval_video_seconds?:number;max_wall_seconds?:number;
     max_unconfirmed_rounds?:number;completion_rounds?:number;max_ticks?:number;
     dtype?:"Video"|"Audio"}
  | {id:string;version:1;operation:"xuexitong.heartbeat.status";course_id?:string}
  | {id:string;version:1;operation:"xuexitong.heartbeat.logs";limit?:number;course_id?:string}
  | {id:string;version:1;operation:"xuexitong.heartbeat.pause";run_id:string}
  | {id:string;version:1;operation:"xuexitong.heartbeat.resume";run_id:string}
  | {id:string;version:1;operation:"xuexitong.heartbeat.stop";run_id:string};

export type XuexitongSettings = {playback_speed:number;concurrency:number;skip_completed:boolean;verify_after_run:boolean};
export type XuexitongCacheStatus={path:string;exists:boolean;symlink:boolean;files:number;bytes:number;markdown:number;images:number};
export type XuexitongCacheClearResult={path:string;removed_files:number;removed_bytes:number;failed:number};
export type XuexitongCleanupStatus={course_id:string;state:"none"|"recycled"|"skipped"|"failed"|"unknown";files?:number;bytes?:number;reason?:string;recycle_path?:string;at?:string;idempotent?:boolean};
export type HeartbeatTaskView={
  task_id:string;run_id:string;course_key:string;chapter_id?:string;chapter:string;title:string;
  state:string;playing_time:number;duration:number;speed:number;
  last_send_state:string;sent_count:number;server_confirmed:boolean;
  server_play_time:number;end_reason:string;confirmed:boolean;resumable:boolean;
};
export type HeartbeatStatus={
  ok:boolean;running:boolean;paused:boolean;run_id:string;course_key:string;
  config:{speed:number;jobs:number;instant_complete:boolean;randomize_interval:boolean};
  task_count:number;tasks:HeartbeatTaskView[];
  queue?:{total_chapters:number;active_chapters:number;paused_chapters:number;
    queued_chapters:number;pending_tasks:number;running_tasks:number}|null;
  heartbeats:{sent:number;server_confirmed:number};
  queue_controls:{pause:boolean;resume:boolean;stop:boolean};
};
export type HeartbeatLog={event:string;at:number;[key:string]:unknown};
export type HeartbeatControlResult={ok:boolean;action?:string;run_id?:string;error?:string};
export type HeartbeatStartResult={
  ok:boolean;started:boolean;run_id:string;course_key:string;
  task_count:number;chapter_count:number;speed:number;jobs:number;instant_complete:boolean;
};
export type XuexitongTaskItem = {id:string;type:string;title:string;chapter_id:string;completed:boolean|null};
export type UpdateMirror="auto"|"gh-proxy.org"|"v4.gh-proxy.org"|"v6.gh-proxy.org"|"gh-proxy.com"|"ghfast.top";
export type UpdateSettings = {channel:"stable"|"beta"; mode:"notify"|"download"; source:"auto"|"github"|"proxy"; mirror:UpdateMirror; fallback:boolean};
export type AvailableUpdate = {version:string;notes:string;downloadable:boolean;route?:string};
export type ReleaseChangelogEntry = {version:string;title:string;notes:string;published_at:string};
export type ZhidaoDocument = {id:string;title:string;content:string};
export type BridgeResponse<T> =
  | {id: string | null; ok: true; data: T}
  | {id: string | null; ok: false; error: string};

export interface PrismxxtTransport {
  request<T>(message: BridgeRequest): Promise<BridgeResponse<T>>;
}

type WithoutEnvelope<T> = T extends unknown ? Omit<T, "id" | "version"> : never;
let serial = 0;
function nextId(): string {
  serial += 1;
  return "ui-" + Date.now().toString(36) + "-" + serial;
}

export function isDesktop(): boolean {
  return typeof window !== "undefined" &&
    Boolean((window as Window & {__TAURI_INTERNALS__?: unknown}).__TAURI_INTERNALS__);
}

/** This build is intentionally a Windows desktop application. */
export function isWindowsDesktop(): boolean {
  if (!isDesktop()) return false;
  if (typeof navigator === "undefined") return true;
  const userAgentData = (navigator as Navigator & {
    userAgentData?: {platform?: string};
  }).userAgentData;
  return /Windows NT/i.test(navigator.userAgent) ||
    userAgentData?.platform?.toLowerCase() === "windows";
}

function classifyTauriInvokeError(value: unknown): string {
  const detail = typeof value === "string" ? value :
    value instanceof Error ? value.message :
    value && typeof value === "object" && "message" in value && typeof value.message === "string"
      ? value.message : "";
  if (detail.includes("Python learning service is missing")) return "BRIDGE_BINARY_MISSING";
  if (detail.includes("Could not start Python service")) return "BRIDGE_START_FAILED";
  if (detail.includes("Python service protocol error")) return "BRIDGE_PROTOCOL_FAILED";
  if (detail.includes("Python service returned an invalid response")) return "BRIDGE_RESPONSE_INVALID";
  if (detail.includes("Python service failed")) return "BRIDGE_PROCESS_FAILED";
  if (detail.includes("Resource directory unavailable")) return "BRIDGE_RESOURCE_DIR_FAILED";
  if (/bridge_request.*(not found|unknown|missing)/i.test(detail)) return "BRIDGE_COMMAND_UNAVAILABLE";
  if (detail.includes("Operation not permitted")) return "BRIDGE_COMMAND_REJECTED";
  return "BRIDGE_NOT_READY";
}

/** Real Tauri/sidecar interface only. A browser preview never simulates a local service. */
export function getPrismxxtTransport(): PrismxxtTransport | null {
  if (!isDesktop()) return null;
  return {
    async request<T>(message: BridgeRequest): Promise<BridgeResponse<T>> {
      try {
        return await invoke<BridgeResponse<T>>("bridge_request", {request: message});
      } catch (error) {
        throw new Error(classifyTauriInvokeError(error));
      }
    }
  };
}

async function checkedRequest<T>(transport: PrismxxtTransport, message: BridgeRequest): Promise<T> {
  const result = await transport.request<T>(message);
  if (!result || result.id !== message.id || typeof result.ok !== "boolean") {
    throw new Error("INVALID_IPC_RESPONSE");
  }
  if (!result.ok) {
    const allowed = new Set(["XUEXITONG_TASK_STOP_TIMEOUT", "INVALID_XUEXITONG_COOKIE", "XUEXITONG_CREDENTIAL_STORAGE_FAILED", "INVALID_XUEXITONG_SETTINGS", "XUEXITONG_SETTINGS_UNAVAILABLE", "XUEXITONG_CACHE_UNAVAILABLE", "INVALID_REQUEST", "UNSUPPORTED_VERSION", "UNKNOWN_PLATFORM",
                             "PLATFORM_NOT_READY", "UNKNOWN_OPERATION", "CREDENTIAL_STORAGE_FAILED", "UPDATE_FAILED", "INVALID_UPDATE_SETTINGS",
                             "UPDATE_NETWORK_FAILED", "UPDATE_RATE_LIMITED", "UPDATE_RELEASE_INVALID", "UPDATE_ASSET_UNAVAILABLE",
                             "UPDATE_DOWNLOAD_FAILED", "UPDATE_CHECKSUM_FAILED", "UPDATE_STORAGE_FAILED", "UPDATE_REDIRECT_REJECTED", "UPDATE_MIRROR_UNAVAILABLE",
                             "INVALID_COOKIE_IMPORT", "COOKIE_IMPORT_FAILED",
                             "LOGIN_REQUIRED", "LOGIN_UNCONFIRMED", "LOGIN_CHECK_UNAVAILABLE",
                             "COURSE_NOT_FOUND", "INVALID_DOCUMENT", "DOCUMENT_UNAVAILABLE", "CONSENT_STORAGE_FAILED",
                             "XUEXITONG_COURSE_REQUIRED", "XUEXITONG_TASK_ALREADY_RUNNING",
                             "XUEXITONG_INVALID_PARAMETER", "XUEXITONG_INVALID_TARGET",
                             "XUEXITONG_SESSION_MISSING", "XUEXITONG_INTERNAL_ERROR",
                             "XUEXITONG_UNKNOWN_OPERATION", "XUEXITONG_TASK_NOT_RUNNING",
                             "XUEXITONG_RUN_ID_MISMATCH", "XUEXITONG_NO_TARGET_FOR_DTYPE",
                             "XUEXITONG_NO_ACTIVE_TASK", "XUEXITONG_RUN_ID_REQUIRED",
                             "XUEXITONG_BROWSER_UNAVAILABLE", "XUEXITONG_BROWSER_LAUNCH_FAILED",
                             "BROWSER_NOT_INSTALLED", "BROWSER_LAUNCH_FAILED",
                             "XUEXITONG_BROWSER_OPEN_FAILED", "XUEXITONG_AUTOMATION_NOT_RUNNING",
                             "XUEXITONG_AUTOMATION_RUNNING", "XUEXITONG_AUTOMATION_UNAVAILABLE",
                             "XUEXITONG_AUTOMATION_FAILED", "XUEXITONG_NOT_LOGGED_IN", "XUEXITONG_NO_COURSE",
                             "BROWSER_UNAVAILABLE", "BROWSER_TIMEOUT", "BROWSER_CALL_FAILED",
                             "XUEXITONG_AI_SETTINGS_UNAVAILABLE", "XUEXITONG_AI_KEY_REQUIRED",
                             "XUEXITONG_LOGIN_REJECTED", "XUEXITONG_LOGIN_PAGE_UNAVAILABLE",
                             "XUEXITONG_LOGIN_FORM_UNAVAILABLE", "XUEXITONG_LOGIN_INPUT_REJECTED",
                             "XUEXITONG_LOGIN_BUSY", "XUEXITONG_LOGIN_NO_SESSION", "XUEXITONG_LOGIN_CAPTCHA_REQUIRED",
                             "XUEXITONG_LOGIN_FAILED", "INVALID_XUEXITONG_LOGIN",
                             "XUEXITONG_QR_UNAVAILABLE",
                             "XUEXITONG_BROWSER_TIMEOUT", "XUEXITONG_BROWSER_CALL_FAILED",
                             "XUEXITONG_QUIZ_PAGE_UNAVAILABLE", "XUEXITONG_QUIZ_UNAVAILABLE",
                             "XUEXITONG_AI_DISABLED", "XUEXITONG_AI_INVALID", "XUEXITONG_AI_UNAVAILABLE",
                             "INVALID_XUEXITONG_AI_SETTINGS", "XUEXITONG_AI_STORAGE_FAILED",
                             "XUEXITONG_AI_MODELS_AUTH", "XUEXITONG_AI_MODELS_UNSUPPORTED", "XUEXITONG_AI_MODELS_UNAVAILABLE"]);
    throw new Error(allowed.has(result.error) ? result.error : "PLATFORM_NOT_READY");
  }
  return result.data;
}

export async function request<T>(message: WithoutEnvelope<BridgeRequest>): Promise<T> {
  const transport = getPrismxxtTransport();
  if (!transport) throw new Error("BRIDGE_NOT_READY");
  const full = {...message, id: nextId(), version: 1} as BridgeRequest;
  return checkedRequest<T>(transport, full);
}

function validPlatform(value: unknown): value is Platform {
  return value === "xuexitong";
}

/** Can be unit-tested with a fake transport; production uses the real Tauri bridge. */
export async function fetchPlatformStatuses(transport: PrismxxtTransport): Promise<PlatformState[]> {
  const data = await checkedRequest<unknown>(transport, {id: nextId(), version: 1, operation: "platform.status"});
  if (!Array.isArray(data)) throw new Error("INVALID_IPC_RESPONSE");
  const result = new Map<Platform, PlatformState>();
  for (const raw of data) {
    if (!raw || typeof raw !== "object") continue;
    const row = raw as Record<string, unknown>;
    if (!validPlatform(row.platform) || typeof row.connected !== "boolean") continue;
    result.set(row.platform, {
      platform: row.platform,
      status: row.connected ? "connected" : "not_connected",
      message: typeof row.message === "string" ? row.message.slice(0, 180) : "连接状态未确认",
      courses: [],
    });
  }
  if (result.size !== 1) throw new Error("INVALID_IPC_RESPONSE");
  // prismxxt 只支持学习通：平台状态中缺学习通视为 IPC 协议异常。
  return ["xuexitong"].map(p => result.get(p as Platform)!);
}

export async function fetchStatuses(): Promise<PlatformState[]> {
  const transport = getPrismxxtTransport();
  if (!transport) throw new Error("BRIDGE_NOT_READY");
  return fetchPlatformStatuses(transport);
}

export async function fetchCourses(transport: PrismxxtTransport, platform: Platform, refresh = false): Promise<Course[]> {
  const data = await checkedRequest<unknown>(transport, {id: nextId(), version: 1, operation: "courses.list", platform, ...(refresh ? {refresh: true} : {})});
  if (!Array.isArray(data)) throw new Error("INVALID_IPC_RESPONSE");
  const result: Course[] = [];
  const seen = new Set<string>();
  for (const raw of data) {
    if (!raw || typeof raw !== "object") throw new Error("INVALID_IPC_RESPONSE");
    const row = raw as Record<string, unknown>;
    if (row.platform !== platform || typeof row.course_id !== "string" || !row.course_id.trim() ||
        typeof row.title !== "string" || !row.title.trim()) throw new Error("INVALID_IPC_RESPONSE");
    const id = row.course_id.slice(0, 128);
    if (seen.has(id)) continue;
    seen.add(id);
    const numeric = row.progress_percent;
    const progress = typeof numeric === "number" && Number.isFinite(numeric) && numeric >= 0 && numeric <= 100
      ? numeric : null;
    result.push({
      platform,
      course_id: id,
      title: cleanCourseTitle(row.title).slice(0, 250),
      progress_percent: progress,
      course_type: row.course_type === "ai" || row.course_type === "shared" ? row.course_type : null,
      stale: row.stale === true,
      progress_evidence: row.progress_evidence === "server_verified" ? "server_verified" : null,
      verified_at: typeof row.verified_at === "string" && row.verified_at.length <= 64 ? row.verified_at : null,
      session_marker: typeof row.session_marker === "string" && /^[a-f0-9]{64}$/.test(row.session_marker) ? row.session_marker : null,
      progress_metric: row.progress_metric === "official_ai_schedule" || row.progress_metric === "knowledge_point_full" || row.progress_metric === "completed_videos" ? row.progress_metric : null,
      cover_url: typeof row.cover_url === "string" && /^https?:\/\/[^\s"']{4,500}$/.test(row.cover_url) ? row.cover_url : undefined,
    });
  }
  return result;
}

export async function fetchCoursesFromDesktop(platform: Platform, refresh = false): Promise<Course[]> {
  const transport = getPrismxxtTransport();
  if (!transport) throw new Error("BRIDGE_NOT_READY");
  return fetchCourses(transport, platform, refresh);
}

/** Only allow fixed update error codes; never show raw network/IPC errors. */
export function friendlyUpdateError(value: unknown): string {
  const code = value instanceof Error ? value.message : typeof value === "string" ? value : "";
  switch (code) {
    case "UPDATE_NETWORK_FAILED": return "无法连接 GitHub 更新接口，请检查网络或代理后重试。";
    case "UPDATE_RATE_LIMITED": return "GitHub 接口暂时限制访问，可稍后检查或从官方发布页下载。";
    case "UPDATE_RELEASE_INVALID": return "GitHub 发布元数据格式异常，未开始下载。";
    case "UPDATE_ASSET_UNAVAILABLE": return "此版本未提供带 SHA-256 校验信息的 Windows x64 安装包。";
    case "UPDATE_DOWNLOAD_FAILED": return "所有已启用下载源均下载失败，断点数据已保留，可稍后重试。";
    case "UPDATE_MIRROR_UNAVAILABLE": return "公共代理无法使用，请选 GitHub 官方源或打开失败自动切换。";
    case "UPDATE_CHECKSUM_FAILED": return "安装包 SHA-256 校验失败，未保存不可信安装包，请从官方发布页重新下载。";
    case "UPDATE_STORAGE_FAILED": return "无法写入prismxxt 更新目录，请检查磁盘空间和文件夹权限。";
    case "UPDATE_REDIRECT_REJECTED": return "下载地址跳转到未认可的网站，已中止以保护安装包安全。";
    case "BRIDGE_NOT_READY":
    case "BRIDGE_RESPONSE_INVALID": return friendlyBridgeError(value);
    default:
      if (code.startsWith("BRIDGE_") || code.startsWith("QUESTIONBANK_") || code.startsWith("YANXI_"))
        return friendlyBridgeError(value);
      return "更新操作失败，原因暂未识别。可从prismxxt GitHub 官方发布页手动下载安装。";
  }
}

export function friendlyBridgeError(value: unknown): string {
  const code = value instanceof Error ? value.message : typeof value === "string" ? value : "";
  switch (code) {
    case "BRIDGE_NOT_READY": return "prismxxt Windows IPC 服务不可用；请检查桌面版和 Python sidecar。";
    case "BRIDGE_BINARY_MISSING": return "安装包缺少 Python Sidecar（studyflow-bridge.exe）；请安装最新完整 Windows 安装包。";
    case "BRIDGE_START_FAILED": return "Python Sidecar 启动失败；请检查 Windows 安全软件是否隔离了 studyflow-bridge.exe。";
    case "BRIDGE_PROTOCOL_FAILED": return "Python Sidecar 已启动，但 JSONL 响应无效；请更新完整安装包。";
    case "BRIDGE_RESPONSE_INVALID": return "Python Sidecar 返回无效数据，本次读取已停止。";
    case "BRIDGE_PROCESS_FAILED": return "Python Sidecar 在处理请求时异常退出。";
    case "BRIDGE_RESOURCE_DIR_FAILED": return "prismxxt 安装资源目录无法定位，请重新安装完整版本。";
    case "BRIDGE_COMMAND_UNAVAILABLE": return "桌面端与前端版本不匹配，请重新安装同一版本。";
    case "BRIDGE_COMMAND_REJECTED": return "桌面端拒绝了此操作（IPC 白名单或参数不匹配），并非 Python sidecar 缺失；请更新prismxxt。";
    case "BROWSER_NOT_INSTALLED": return "未找到可用于登录的 Edge 或 Chrome，请安装后重试。";
    case "BROWSER_LAUNCH_FAILED": return "无法启动后台登录，请重试或改用导入 Cookie。";
    case "XUEXITONG_QR_UNAVAILABLE": return "二维码生成失败，正在准备学习通官方登录窗口。";
    case "XUEXITONG_LOGIN_BUSY": return "已有一次登录正在进行，请等它结束后再试。";
    case "XUEXITONG_LOGIN_CAPTCHA_REQUIRED": return "学习通要求额外验证，请改用学习通 App 扫码登录。";
    case "XUEXITONG_LOGIN_REJECTED": return "学习通拒绝了这次登录，请核对手机号和密码。";
    case "XUEXITONG_LOGIN_PAGE_UNAVAILABLE": return "打不开学习通登录页，请检查网络后重试。";
    case "XUEXITONG_LOGIN_FORM_UNAVAILABLE": return "学习通登录页结构发生变化，暂时无法自动填写。";
    case "XUEXITONG_LOGIN_INPUT_REJECTED": return "登录页没有接受填入的账号或密码，请稍后重试或改用粘贴 Cookie。";
    case "XUEXITONG_LOGIN_NO_SESSION": return "登录流程结束了，但没有取得学习通会话，请重试。";
    case "XUEXITONG_LOGIN_FAILED": return "登录过程出现未预期的错误，请重试或改用粘贴 Cookie。";
    case "INVALID_XUEXITONG_LOGIN": return "手机号须为 5 至 64 个字符、密码 1 至 128 个字符，且不能含换行。";
    case "XUEXITONG_AUTOMATION_RUNNING": return "已有浏览器自动化任务在运行或暂停，请先在所属课程停止该任务。";
    case "XUEXITONG_AUTOMATION_NOT_RUNNING": return "当前没有可控制的浏览器自动化任务，请刷新状态。";
    case "XUEXITONG_AUTOMATION_UNAVAILABLE":
    case "XUEXITONG_AUTOMATION_FAILED": return "浏览器自动化未能运行，请查看运行状态和日志。";
    case "XUEXITONG_NO_COURSE": return "请先选择有效的学习通课程，再开始浏览器自动化。";
    case "XUEXITONG_NOT_LOGGED_IN": return "自动化浏览器尚未登录学习通。请确认prismxxt 内已登录，再打开对应课程。";
    case "BROWSER_UNAVAILABLE":
    case "XUEXITONG_BROWSER_UNAVAILABLE": return "未连接到prismxxt 打开的学习通页面。请在「浏览器自动化」中打开课程页，等页面显示后再重试。";
    case "XUEXITONG_BROWSER_LAUNCH_FAILED": return "自动化浏览器启动失败，请检查 Edge 或 Chrome 是否可用。";
    case "BROWSER_TIMEOUT":
    case "XUEXITONG_BROWSER_TIMEOUT": return "浏览器响应超时，请重试。";
    case "BROWSER_CALL_FAILED":
    case "XUEXITONG_BROWSER_CALL_FAILED": return "浏览器调试接口调用失败，请重启浏览器后重试。";
    case "XUEXITONG_QUIZ_PAGE_UNAVAILABLE": return "没有检测到已打开的学习通页面。请先在prismxxt 里打开课程并进入要做的那一页，再点这个按钮。";
    case "XUEXITONG_QUIZ_UNAVAILABLE": return "答题过程中浏览器没有响应，请确认浏览器窗口还在、页面没有关闭后重试。";
    case "XUEXITONG_AI_KEY_REQUIRED": return "当前 AI 提供商缺少 API 密钥，请在「设置 → AI 答题」里补填后重试。";
    case "XUEXITONG_AI_DISABLED": return "还没有配置 AI 通道。请到「设置 → AI 答题」粘贴 API Key 并启用后再试。";
    case "XUEXITONG_AI_INVALID":
    case "INVALID_XUEXITONG_AI_SETTINGS": return "AI 配置不符合要求，请检查 HTTPS 地址、模型和密钥格式。";
    case "XUEXITONG_AI_STORAGE_FAILED": return "无法写入本机 AI 设置。请检查prismxxt 数据目录的写入权限和磁盘空间。";
    case "XUEXITONG_AI_UNAVAILABLE": return "无法读取本机 AI 设置。请检查数据目录权限或重新保存配置。";
    case "XUEXITONG_AI_MODELS_AUTH": return "提供商拒绝了 API 密钥或没有模型列表权限，请核对密钥与权限。";
    case "XUEXITONG_AI_MODELS_UNSUPPORTED": return "该地址未提供兼容的模型列表。请检查 API 地址；也可使用预置模型或手动添加模型 ID。";
    case "XUEXITONG_AI_MODELS_UNAVAILABLE": return "暂时无法获取模型。请检查网络和 API 地址；也可使用预置模型或手动添加模型 ID。";
    case "XUEXITONG_AI_TEST_AUTH": return "连通性测试失败：提供商拒绝了 API 密钥（401/403），请核对密钥是否正确。";
    case "XUEXITONG_AI_TEST_MODEL": return "连通性测试失败：该模型或接口路径不存在（404），请检查模型 ID 与 API 地址。";
    case "XUEXITONG_AI_TEST_UNAVAILABLE": return "连通性测试失败：无法连接或返回内容异常，请检查网络、API 地址与代理设置。";
    case "QUESTIONBANK_UNKNOWN_PROVIDER": return "该题库尚未接入prismxxt，请在设置里选择已支持的题库。";
    case "QUESTIONBANK_INVALID_TOKEN": return "Token 内容不符合所选题库的格式要求。";
    case "QUESTIONBANK_INVALID_LABEL": return "Token 备注须为 1 至 50 个字符。";
    case "QUESTIONBANK_INVALID_TOKEN_ID": return "Token 标识无效，请重新加载题库列表。";
    case "QUESTIONBANK_TOKEN_NOT_FOUND": return "没有找到选中的 Token，请在题库设置里重新选择。";
    case "QUESTIONBANK_TOKEN_LIMIT": return "同一题库最多保存 100 条 Token。";
    case "QUESTIONBANK_INVALID_BATCH": return "请每行粘贴一条 Token，最多 100 行，且不能包含无效字符。";
    case "QUESTIONBANK_INVALID_ROTATION": return "请选择固定使用或轮流使用模式。";
    case "QUESTIONBANK_CHECK_UNSUPPORTED": return "当前题库没有可用的 Token 状态检测接口。";
    case "QUESTIONBANK_TOKEN_DUPLICATE": return "这条 Token 已存在于当前题库。";
    case "QUESTIONBANK_INVALID_QUESTION": return "题目数据不符合要求，请检查题干、题型和选项。";
    case "QUESTIONBANK_BAD_RESPONSE": return "题库提供方返回的数据格式不符合要求，本次结果未被采用。";
    case "QUESTIONBANK_STORAGE_FAILED": return "本机题库 Token 保险库不可读，请检查 Windows 用户权限和旧 Token。";
    case "QUESTIONBANK_UNAVAILABLE": return "共享题库服务不可用，请检查桌面版安装包。";
    case "YANXI_WINDOWS_ONLY": return "言溪本地 Token 存储仅支持 Windows EXE。";
    case "YANXI_INVALID_TOKEN": return "言溪 Token 格式不正确，请检查后重新输入。";
    case "YANXI_TOKEN_STORAGE_FAILED": return "无法读取或保存本机加密 Token，请重新配置。";
    case "YANXI_NOT_CONFIGURED": return "请先配置言溪题库 Token。";
    case "YANXI_INVALID_QUERY": return "请输入有效的题目内容，单题不超过 4000 字。";
    case "YANXI_QUOTA_EXHAUSTED": return "言溪 Token 查询次数不足，请查看言溪控制台。";
    case "YANXI_TOKEN_REJECTED": return "言溪服务端未接受 Token，请核对 Token 和权限。";
    case "YANXI_RATE_LIMITED": return "言溪服务限制了查询频率，请稍后手动重试。";
    case "YANXI_REDIRECT_BLOCKED": return "言溪接口发生重定向，为保护 Token 已拒绝转发。";
    case "YANXI_NETWORK_FAILED": return "连接言溪题库失败，请检查网络。";
    case "YANXI_BAD_RESPONSE": return "言溪接口响应格式异常，未采用该结果。";
    case "YANXI_UPSTREAM_UNAVAILABLE": return "言溪查询服务暂时不可用。";
    case "UCAMPUS_SOCKET_TOKEN_REQUIRED": return "请先在 U校园账号设置中填写本人会话的内容授权令牌。";
    case "UCAMPUS_SOCKET_HANDSHAKE_UNVERIFIED": return "旧版 WebSocket 握手未通过，当前接口可能不兼容 U校园5.0。";
    case "UCAMPUS_SOCKET_NAMESPACE_UNVERIFIED": return "旧版 Socket.IO 命名空间认证未通过。";
    case "UCAMPUS_SOCKET_TRANSPORT_UNKNOWN": return "U校园 WebSocket 连接失败或超时，请检查网络和本机会话。";
    case "UCAMPUS_SOCKET_BAD_FRAME": return "U校园 WebSocket 返回了无法识别的数据。";
    case "UCAMPUS_SOCKET_NO_ACK": return "U校园 WebSocket 未按预期响应。";
    case "UCAMPUS_COURSE_REQUIRED": return "请先选择 U校园真实课程。";
    case "UCAMPUS_INVALID_PARAMETER": return "本地心跳参数不符合要求。";
    case "UCAMPUS_INVALID_MEDIA_TASK": return "课程资源标识不正确。";
    case "UCAMPUS_NO_MEDIA_TASKS": return "本单元没有可识别的待学习视频或音频资源。";
    case "UCAMPUS_TASK_ALREADY_RUNNING": return "当前已有 U校园本地运行任务。";
    case "UCAMPUS_TASK_NOT_RUNNING": return "当前没有正在运行的 U校园本地任务。";
    case "UCAMPUS_RUN_ID_MISMATCH": return "运行 ID 或课程不匹配，请刷新。";
    case "UCAMPUS_RUNTIME_UNAVAILABLE": return "U校园本地任务服务不可用。";
    case "UCAMPUS_OPEN_ID_REQUIRED": return "当前 U校园会话缺少可核验的 openId，无法读取单元与任务。请重新登录或更新本机会话。";
    case "UCAMPUS_AI_ONLY": return "目前单元与任务读取仅支持 U校园5.0 AI版。";
    case "UCAMPUS_SESSION_MISSING": return "请先配置 U校园登录会话。";
    case "UCAMPUS_SESSION_EXPIRED": return "U校园 JWT 自报已过期，或课程接口拒绝了当前登录会话。请重新完成官方登录并导入最新会话。";
    case "UCAMPUS_CONTENT_AUTH_REJECTED": return "课程登录不一定失效：U校园内容进度接口未接受当前内容侧认证（HTTP 401）。请在账号与连接中重新验证；若课程可读，核对内容授权令牌，不要反复重登。";
    case "UCAMPUS_CONTENT_ACCESS_DENIED": return "课程登录不一定失效：U校园内容进度接口拒绝访问（HTTP 403），可能是课程权限或内容侧认证要求。请确认本人在官网能进入该课程单元。";
    case "UCAMPUS_MONITOR_STORAGE_FAILED": return "U校园断点核验记录保存失败，请检查本机权限与存储空间。";
    case "UCAMPUS_MONITOR_UNAVAILABLE": return "U校园进度核验任务暂不可用。";
    case "INVALID_UCAMPUS_LOGIN": return "请输入有效的 U校园账号和密码。";
    case "UCAMPUS_LOGIN_UNAVAILABLE": return "U校园 SSO 登录接口请求失败，请检查网络或稍后再试。";
    case "UCAMPUS_LOGIN_REJECTED": return "U校园未接受本次登录，请检查账号密码及平台账号状态。";
    case "UCAMPUS_LOGIN_FORMAT_UNVERIFIED": return "U校园 SSO 返回的数据结构与当前适配器不一致，未保存会话。";
    case "UCAMPUS_LOGIN_VERIFICATION_REQUIRED": return "U校园要求图片或数字验证码，请在官方登录窗口查看并手动填写。prismxxt 不会自动识别或绕过验证码。";
    case "UCAMPUS_LOGIN_RATE_LIMITED": return "U校园限制了本次登录请求，请遵循平台提示后再试。";
    case "UCAMPUS_CATALOG_UNAVAILABLE": return "U校园课程接口请求失败，请检查网络、账号与接口版本。";
    case "UCAMPUS_CATALOG_FORMAT_UNVERIFIED": return "U校园课程接口返回了未知数据格式；未生成任何模拟课程，请核验平台版本。";
    case "UCAMPUS_PROGRESS_FORMAT_UNVERIFIED": return "U校园返回的数据结构与已知开源接口不一致，未推断任何进度。";
    case "UCAMPUS_PROGRESS_UNAVAILABLE": return "U校园单元/任务进度接口请求失败，请检查账号、网络和课程。";
    case "INVALID_UCAMPUS_CONFIG": return "U校园配置不符合要求：仅支持官方 HTTPS 域名与正确格式的登录会话。";
    case "UCAMPUS_CREDENTIAL_STORAGE_FAILED": return "U校园本机加密会话无法读取或保存，请检查用户目录权限。";
    case "UCAMPUS_INVALID_FABRICATED_PARAMETER": return "虚构心跳参数超出允许范围。";
    case "UCAMPUS_INVALID_FABRICATED_TARGET": return "课程资源标识校验失败，已停止发送。";
    case "UCAMPUS_INVALID_FABRICATED_PAYLOAD": return "虚构心跳包字段校验失败，已停止发送。";
    case "UCAMPUS_INVALID_FABRICATED_SEQUENCE": return "虚构心跳序号不合法。";
    case "UCAMPUS_RATE_LIMITED": return "U校园提示操作过于频繁，已按上游冷却策略重试。";
    case "UCAMPUS_SUBMIT_REJECTED": return "U校园拒绝了完成申报，本次未记为通过。";
    case "UCAMPUS_SUBMIT_UNVERIFIED": return "完成申报返回了无法核验的结果，本次未记为通过。";
    case "UCAMPUS_SEND_UNAVAILABLE": return "无法连接 U校园提交接口，请检查网络与本机会话。";
    case "UCAMPUS_SENDER_UNAVAILABLE": return "虚构心跳发送器未就绪，请重新配置会话。";
    case "UCAMPUS_RUN_FAILED": return "本机任务运行异常，已隐藏可能包含会话信息的错误详情。";
    case "UCAMPUS_CLEANUP_FAILED": return "任务结束时关闭通信连接失败，未将其视为平台完成证明。";
    case "XUEXITONG_TASK_STOP_TIMEOUT": return "学习通任务尚未安全停止，请稍后重试退出或切换账号。";
    case "INVALID_XUEXITONG_SETTINGS": return "学习通参数超出允许范围，原设置未修改。";
    case "XUEXITONG_SETTINGS_UNAVAILABLE": return "学习通本机设置保存失败，请检查本地文件权限。";
    case "XUEXITONG_CACHE_UNAVAILABLE": return "临时题目缓存读取或清理失败，请检查安装目录权限。";
    case "INVALID_XUEXITONG_COOKIE": return "学习通登录会话格式不正确，请确认包含有效的 _uid/UID。";
    case "XUEXITONG_CREDENTIAL_STORAGE_FAILED": return "学习通本机加密会话无法读取或保存，请检查用户目录权限。";
    case "INVALID_IPC_RESPONSE": return "本机数据响应不符合协议，课程未加载。";
    case "PLATFORM_NOT_READY": return "真实平台课程读取失败；请检查账号、网络和原版运行时。";
    case "CREDENTIAL_STORAGE_FAILED": return "本机加密登录凭据无法读取或保存，请检查用户目录权限。";
    case "INVALID_YUKETANG_CONFIGURATION": return "雨课堂配置格式无效：请核对 Session ID、CSRF Token，并确保课堂 ID 和学校 ID 均为 1–24 位数字。";
    case "YUKETANG_SETTINGS_UNAVAILABLE": return "原版雨课堂配置未能读取或保存；旧配置未被覆盖。";
    case "INVALID_YUKETANG_SETTINGS": return "雨课堂参数不符合原版可用范围，未保存。";
    case "UNSUPPORTED_VERSION": return "桌面端与数据服务协议版本不一致。";
    case "UNKNOWN_PLATFORM": return "不支持该学习平台。";
    case "INVALID_REQUEST": return "本机请求格式有误。";
    case "ZHIDAO_QR_UNAVAILABLE": return "知到扫码服务尚不可用，检查原版安装与网络。";
    case "INVALID_COOKIE_IMPORT": return "Cookie 内容为空、格式不正确或超过原版支持的大小。";
    case "ZHIDAO_PROGRESS_FAILED": return "知到服务器进度读取失败；旧记录保持不变。";
    case "COURSE_NOT_FOUND": return "当前登录会话中找不到这门课程，请先重新同步课程。";
    case "COURSE_ROUTE_UNAVAILABLE": return "当前课程缺少原版播放器需要的安全路由信息，请重新同步课程。";
    case "PLAYER_SETTINGS_UNAVAILABLE": return "知到播放器设置读取或保存失败，旧设置保持不变。";
    case "INVALID_PLAYER_SETTINGS": return "知到播放器参数无效，未保存。";
    case "ZHS_SETTINGS_UNAVAILABLE": return "ZHS 参数读取或保存失败，原版设置未修改。";
    case "INVALID_ZHS_SETTINGS": return "ZHS 参数超出原版支持范围，未保存。";
    case "LOGIN_REQUIRED": return "本机没有知到登录凭证，请在知到账户页扫码登录。";
    case "LOGIN_UNCONFIRMED": return "知到登录状态尚未确认：可能是网络、CAS 服务或会话过期，请先检查连接状态。";
    case "LOGIN_CHECK_UNAVAILABLE": return "知到会话检测运行失败，无法确认是否已登录；无需立即重复扫码。";
    case "NOT_AI_COURSE": return "只有 AI 课程的知识点有掌握度习题。";
    case "MASTERY_UNAVAILABLE": return "该知识点的掌握度暂时读不到。";
    case "PAPER_UNAVAILABLE": return "服务器没有返回可作答的练习卷。";
    case "PAPER_EMPTY": return "本轮练习没有题目。";
    case "NO_ACTIVE_ROUND": return "当前没有进行中的一轮，请先开始练习。";
    case "ROUND_EXPIRED": return "这一轮已超时，重新开始即可。";
    case "QUESTION_NOT_IN_ROUND": return "这道题不属于当前这一轮。";
    case "EMPTY_ANSWER": return "请先选择或填写答案。";
    case "ANSWER_SAVE_FAILED": return "这一题没保存成功，可以重试。";
    case "SUBMIT_FAILED": return "提交失败，请核对服务器状态。";
    case "SUBMIT_IN_PROGRESS": return "本轮提交还在处理中，请不要重复操作。";
    case "SUBMIT_STATUS_UNKNOWN": return "提交结果尚未确认，点击核验提交状态；不会再次发送提交。";
    case "ROUND_ALREADY_SUBMITTED": return "本轮已提交或状态未确认，不能再保存答案，请先核对结果。";
    case "MASTERY_AUTO_RUNNING": return "当前课程正在自动完成掌握度，请先暂停或结束自动任务后再手动操作。";
    case "MASTERY_AUTO_NOT_RUNNING": return "当前没有正在运行的掌握度自动任务，请刷新状态。";
    case "AI_KEY_REQUIRED": return "选择 AI 答题策略时必须提供本次使用的 DeepSeek API Key。";
    case "ZHS_MASTERY_UNAVAILABLE": return "掌握度服务读取失败，稍后再试。";
    case "ZHIDAO_DIAGNOSE_FAILED": return "知到连接诊断未能完成。";
    case "ZHIDAO_DATA_CLEAR_FAILED": return "知到本地数据清理失败；未删除未列入清单的数据。";
    case "INVALID_DOCUMENT": return "请求的说明文档不存在。";
    case "DOCUMENT_UNAVAILABLE": return "说明文档暂不可读取。";
    case "CONSENT_STORAGE_FAILED": return "首次使用声明状态无法保存，请检查本机应用数据目录。";
    case "XUEXITONG_COURSE_REQUIRED": return "请先选择课程再启动本地心跳任务。";
    case "XUEXITONG_TASK_ALREADY_RUNNING": return "已有心跳任务在运行，请先停止。";
    case "XUEXITONG_INVALID_PARAMETER": return "心跳参数无效，检查速度与并发范围。";
    case "XUEXITONG_INVALID_TARGET": return "任务点信息不完整，请重新读取章节任务。";
    case "XUEXITONG_SESSION_MISSING": return "学习通会话未配置，请先登录。";
    case "XUEXITONG_TASK_NOT_RUNNING": return "当前没有运行中的心跳任务。";
  case "XUEXITONG_NO_ACTIVE_TASK": return "当前账号或课程下没有活动心跳任务，请先启动。";
    case "XUEXITONG_RUN_ID_REQUIRED": return "当前任务缺少运行 ID，请刷新课程状态后重试。";
    case "XUEXITONG_RUN_ID_MISMATCH": return "运行 ID 不匹配，请刷新状态后重试。";
    case "XUEXITONG_INTERNAL_ERROR": return "本地心跳服务内部错误，请查看运行日志。";
    case "XUEXITONG_UNKNOWN_OPERATION": return "不支持的心跳操作。";
    case "XUEXITONG_NO_TARGET_FOR_DTYPE": return "所选任务类型下没有可运行的任务点。";
    case "COOKIE_IMPORT_FAILED": return "Cookie 登录组件异常或无法完成服务器核验，请运行连接诊断。";
    default: return "本机服务调用失败，请检查运行环境。";
  }
}

/** Shared question-bank contracts: usable from any learning/assignment component. */
export type QuestionBankProvider={id:string;name:string;description:string;homepage?:string|null;quota_unit?:string;supports_check?:boolean};
export type QuestionBankToken={id:string;provider_id:string;label:string;active:boolean;
  validity?:"unchecked"|"valid"|"invalid"|"unknown";checked_at?:string|null;
  remaining?:number|null;balance_at?:string|null;check_reason?:string|null;};
export type QuestionBankState={providers:QuestionBankProvider[];tokens:QuestionBankToken[];
  rotation_modes?:Record<string,"fixed"|"round_robin">;added?:number;skipped?:number;};
export type QuestionBankQuestion={
  title:string;question_type?:string;
  options?:string|Array<{key?:string;text:string}>;
};
export type QuestionBankAnswer={
  found:boolean;answer:string;remaining:number|null;
  status:"matched"|"not_found";source?:string;
  provider_id:string;provider_name:string;
  token_id:string;token_label:string;verified:false;
};
export function questionBankList():Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.list"});
}
export function questionBankImportTokens(provider_id:string,lines:string):Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.import",provider_id,lines});
}
export function questionBankSetRotation(provider_id:string,mode:"fixed"|"round_robin"):Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.rotation",provider_id,mode});
}
export function questionBankSelectToken(token_id:string):Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.select",token_id});
}
export function questionBankCheckToken(token_id:string,include_quota=false):Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.check",token_id,include_quota});
}
export function questionBankRemoveToken(token_id:string):Promise<QuestionBankState>{
  return request<QuestionBankState>({operation:"questionbank.tokens.remove",token_id});
}
export function questionBankQuery(
  provider_id:string,question:QuestionBankQuestion,token_id?:string
):Promise<QuestionBankAnswer>{
  return request<QuestionBankAnswer>({operation:"questionbank.query",provider_id,question,
    ...(token_id?{token_id}:{})});
}

// ---------------------------------------------------------------------------
// 学习通浏览器自动化
//
// 真正的浏览器驱动与页面操作由 Python 侧完成；前端只负责状态、控制与设置。
// 所有响应字段都以 Python 侧返回结构为准，不在前端推测进度。
// ---------------------------------------------------------------------------

/** 头部账号卡片：姓名与头像来自已登录页面的页头，失败时留空。 */
export type XuexitongSessionAccount = {
  remembered:boolean;phone:string;connected:boolean;uid:string;
  display_name:string;avatar_url:string;
};

/** 扫码登录的三态：等待扫码、已确认、二维码失效需要刷新。 */
export type XuexitongQrState = "pending"|"confirmed"|"expired";
export type XuexitongQrReply = {
  state:XuexitongQrState;image:string;attempt_id:string;account?:XuexitongSessionAccount;
};

export type XuexitongQrStartReply = {state:"pending";image:string;attempt_id:string};

export type XuexitongOfficialLoginOpenReply = {attempt_id:string};
export type XuexitongOfficialLoginPollReply = {
  state:"pending"|"confirmed"|"closed";stage?:"waiting"|"scanned";account?:XuexitongSessionAccount;
};

/** The official page is opened by Tauri in its own child WebView, not the Python bridge. */
export function xuexitongOfficialLoginOpen():Promise<XuexitongOfficialLoginOpenReply>{
  return invoke<XuexitongOfficialLoginOpenReply>("studyflow_official_login_open");
}

export function xuexitongOfficialLoginPoll(attemptId:string):Promise<XuexitongOfficialLoginPollReply>{
  return invoke<XuexitongOfficialLoginPollReply>("studyflow_official_login_poll",{attemptId});
}

export function xuexitongOfficialLoginCancel(attemptId:string):Promise<void>{
  return invoke<void>("studyflow_official_login_cancel",{attemptId});
}

export type XuexitongBrowserStatus = {
  running:boolean;port:number;url:string|null;browser:string|null;
  profile_dir:string;message:string;
};

export type XuexitongAutomationState = "idle"|"running"|"paused"|"stopping"|"done"|"error";

export type XuexitongTaskMode = "all"|"document"|"quiz";

export type XuexitongAutomationOptions = {
  playback_speed?:number;auto_video?:boolean;auto_document?:boolean;
  quiz_mode?:"off"|"assist"|"auto";
  /** 任务类型：习题模式只做章节测验与练习，其余过滤媒体与文档任务点。 */
  task_mode?:XuexitongTaskMode;
  /** 独立章节并发数；每个章节在自己的浏览器标签页中执行。 */
  concurrency?:number;
  /** 无窗口刷课：仅媒体/文档任务可用，含习题的任务会被后端强制关闭。 */
  windowless?:boolean;
  skip_completed?:boolean;
  verify_after_run?:boolean;
};

export type XuexitongAutomationStats = {
  chapters_done:number;tasks_done:number;quizzes_done:number;skipped:number;
};

/** 一个视频/音频任务点的实时进度；并发章节各自维护一行。 */
export type XuexitongAutomationMedia = {
  id:string;chapter_id:string;chapter:string;label:string;kind:string;
  index:number;total:number;progress:number;state:string;
};

/** 涓€涓珷鑺傜殑鐙珛鐘舵€侊紱骞跺彂鏃跺悇鑷帹杩涳紝涓嶄簰鐩歌鐩栥€?*/
export type XuexitongAutomationChapter = {
  id:string;title:string;index:number;state:string;message:string;
  task_index:number;task_total:number;task_kind:string;progress:number;
  media_total:number;media_done:number;started_at:string;finished_at:string;
};

export type XuexitongAutomationStatus = {
  run_id:string|null;state:XuexitongAutomationState;
  course_id:string|null;course_title:string|null;chapter_title:string|null;
  task_index:number;task_total:number;task_kind:string;task_progress:number;
  media?:XuexitongAutomationMedia[];
  chapters?:XuexitongAutomationChapter[];
  concurrency?:number;
  current_url:string|null;started_at:string|null;finished_at:string|null;message:string;
  stats:XuexitongAutomationStats;
  cleanup?:XuexitongCleanupStatus;
  task_mode?:XuexitongTaskMode|"";error?:string;
};

export type XuexitongAutomationLogEntry = {at:string;level:string;message:string};

export type XuexitongAiProtocol = "openai";

/** 已配置的提供商；api_key 只在上行时出现，后端不会回传。 */
export type XuexitongAiProvider = {
  id:string;label:string;base_url:string;protocol:XuexitongAiProtocol;
  models:string[];has_api_key:boolean;
};

/** 只读预置提供商：用户点「添加」后变成 providers 里的一条。 */
export type XuexitongAiPreset = {
  id:string;label:string;base_url:string;protocol:XuexitongAiProtocol;models:string[];
};

export type XuexitongAiSettings = {
  enabled:boolean;
  provider_id:string;
  model:string;
  has_api_key:boolean;
  providers:XuexitongAiProvider[];
  presets:XuexitongAiPreset[];
};

/** api_key 省略或空串表示保留该提供商已存的密钥。 */
export type XuexitongAiProviderInput = {
  id:string;label:string;base_url:string;protocol?:XuexitongAiProtocol;
  models:string[];api_key?:string;
};
export type XuexitongAiModelSource = Pick<XuexitongAiProviderInput,"id"|"base_url"|"protocol"|"api_key">;
/** 连通性测试额外带一个模型；不填则用提供商默认模型。 */
export type XuexitongAiTestSource = XuexitongAiModelSource & {model?:string};
export type XuexitongAiSettingsInput = {
  enabled:boolean;provider_id:string;model:string;providers:XuexitongAiProviderInput[];
};

export type XuexitongAutomationStartInput = {
  course_id?:string;course_title?:string;chapter_id?:string;options?:XuexitongAutomationOptions;
};

export function xuexitongSessionAccount():Promise<XuexitongSessionAccount>{
  return request<XuexitongSessionAccount>({operation:"xuexitong.session.account"});
}

export function xuexitongSessionLogin(phone:string,password:string,remember=false):Promise<XuexitongSessionAccount>{
  return request<XuexitongSessionAccount>({operation:"xuexitong.session.login",phone,password,remember});
}

export function xuexitongSessionProfile(refresh = false):Promise<XuexitongSessionAccount>{
  return request<XuexitongSessionAccount>({operation:"xuexitong.session.profile",
    ...(refresh?{refresh}:{})});
}

export function xuexitongQrStart():Promise<XuexitongQrStartReply>{
  return request<XuexitongQrStartReply>({operation:"xuexitong.session.qr.start"});
}

export function xuexitongQrPoll(attempt_id:string):Promise<XuexitongQrReply>{
  return request<XuexitongQrReply>({operation:"xuexitong.session.qr.poll",attempt_id});
}

export async function xuexitongQrCancel(attempt_id:string):Promise<void>{
  await request<{cancelled:boolean}>({operation:"xuexitong.session.qr.cancel",attempt_id});
}

export type XuexitongQuizAnswerResult = {
  mode:string;status:string;answered:number;total:number;reason:string;
};

export function xuexitongQuizAnswer(mode:"assist"|"auto"="assist"):Promise<XuexitongQuizAnswerResult>{
  return request<XuexitongQuizAnswerResult>({operation:"xuexitong.quiz.answer",mode});
}

export function xuexitongBrowserStatus():Promise<XuexitongBrowserStatus>{
  return request<XuexitongBrowserStatus>({operation:"xuexitong.browser.status"});
}

export function xuexitongBrowserLaunch(url?:string):Promise<XuexitongBrowserStatus>{
  return request<XuexitongBrowserStatus>({operation:"xuexitong.browser.launch",...(url?{url}:{})});
}

export function xuexitongBrowserLoginCheck():Promise<{logged_in:boolean|null}>{
  return request<{logged_in:boolean|null}>({operation:"xuexitong.browser.login_check"});
}

export function xuexitongBrowserOpen(url:string):Promise<{opened:boolean}>{
  return request<{opened:boolean}>({operation:"xuexitong.browser.open",url});
}

export function xuexitongBrowserClose():Promise<{closed:boolean}>{
  return request<{closed:boolean}>({operation:"xuexitong.browser.close"});
}

export function xuexitongAutomationStart(input:XuexitongAutomationStartInput = {}):Promise<{run_id:string}>{
  return request<{run_id:string}>({operation:"xuexitong.automation.start",...input});
}

export function xuexitongAutomationStatus():Promise<XuexitongAutomationStatus>{
  return request<XuexitongAutomationStatus>({operation:"xuexitong.automation.status"});
}

export function xuexitongAutomationControl(action:"pause"|"resume"|"stop",runId?:string):Promise<{state:string}>{
  const operation = ({pause:"xuexitong.automation.pause",resume:"xuexitong.automation.resume",
    stop:"xuexitong.automation.stop"} as const)[action];
  return request<{state:string}>({operation,...(runId?{run_id:runId}:{})});
}

export function xuexitongAutomationLogs(limit?:number):Promise<{entries:XuexitongAutomationLogEntry[];run_id?:string|null}>{
  return request<{entries:XuexitongAutomationLogEntry[];run_id?:string|null}>({operation:"xuexitong.automation.logs",
    ...(limit?{limit}:{})});
}

export function xuexitongAiSettingsGet():Promise<XuexitongAiSettings>{
  return request<XuexitongAiSettings>({operation:"xuexitong.ai.settings.get"});
}

export function xuexitongAiModelsList(provider:XuexitongAiModelSource):Promise<{models:string[]}>{
  return request<{models:string[]}>({operation:"xuexitong.ai.models.list",provider});
}

export function xuexitongAiTest(provider:XuexitongAiTestSource):Promise<{model:string;latency_ms:number;reply:string}>{
  return request<{model:string;latency_ms:number;reply:string}>({operation:"xuexitong.ai.test",provider});
}

export function xuexitongAiSettingsSave(settings:XuexitongAiSettingsInput):Promise<XuexitongAiSettings>{
  return request<XuexitongAiSettings>({operation:"xuexitong.ai.settings.save",settings});
}

export function xuexitongCacheStatus():Promise<XuexitongCacheStatus>{
  return request<XuexitongCacheStatus>({operation:"xuexitong.cache.get"});
}

export function xuexitongCacheClear():Promise<XuexitongCacheClearResult>{
  return request<XuexitongCacheClearResult>({operation:"xuexitong.cache.clear"});
}
export function xuexitongCleanupStatus(course_id:string):Promise<XuexitongCleanupStatus>{
  return request<XuexitongCleanupStatus>({operation:"xuexitong.cleanup.status",course_id});
}

