// 学习通浏览器自动化面板：前端只负责展示与控制，真正的浏览器驱动在 Python 侧。
// 面板原样呈现后端返回的状态、统计与日志，不在本地推算进度。
// 后端尚未实现的操作（例如 UNKNOWN_OPERATION）降级为一行人话提示，不抛异常。
import {useCallback,useEffect,useRef,useState} from "react";
import type {TaskRecorder} from "../activity";
import type {Course} from "../types";
import {TASK_KIND_LABELS} from "../xuexitongCatalog";
import {
  friendlyBridgeError,request,
  xuexitongAutomationControl,xuexitongAutomationLogs,
  xuexitongAutomationStart,xuexitongAutomationStatus,
  xuexitongBrowserClose,xuexitongBrowserLaunch,xuexitongBrowserOpen,xuexitongBrowserStatus,
  type XuexitongAutomationLogEntry,type XuexitongAutomationStatus,type XuexitongBrowserStatus,
  type XuexitongSettings,type XuexitongTaskMode,
} from "../bridge";

import "./XuexitongAutomationPanel.css";

const COURSE_ENTRY_URL = "https://mooc1.chaoxing.com/visit/interaction";
const POLL_INTERVAL_MS = 2500;
const LOG_LIMIT = 200;

const stateLabels: Record<string, string> = {
  idle: "空闲", running: "运行中", paused: "已暂停", stopping: "正在停止", done: "已完成", error: "出错",
};

const chapterStateLabels: Record<string, string> = {
  pending: "等待", running: "进行中", done: "完成", skipped: "跳过", error: "失败",
};

const controlLabels: Record<"pause" | "resume" | "stop", string> = {
  pause: "暂停自动化", resume: "继续自动化", stop: "停止自动化",
};

/** 后端错误统一转成一行人话；UNKNOWN_OPERATION 说明 Python 侧还没上线。 */
const describeError = (error: unknown): string => {
  const code = error instanceof Error ? error.message : String(error ?? "");
  if (code === "UNKNOWN_OPERATION") return "浏览器自动化后端尚未就绪（后端返回 UNKNOWN_OPERATION），Python 侧实现完成后即可使用。";
  if (code === "BRIDGE_NOT_READY") return "请在 Windows 桌面版中使用浏览器自动化。";
  if (code === "AUTOMATION_UNAVAILABLE" || code === "BROWSER_UNAVAILABLE") return "自动化服务当前不可用，请稍后重试。";
  if (code === "BROWSER_LAUNCH_FAILED") return "浏览器启动失败，请检查本机浏览器安装与配置目录。";
  if (code === "BROWSER_OPEN_FAILED") return "打开课程页失败，请确认浏览器已启动且地址有效。";
  if (code === "AI_KEY_REQUIRED") return "启用 AI 辅助前需要先保存 API Key。";
  if (code === "AI_SETTINGS_UNAVAILABLE") return "AI 设置服务当前不可用。";
  try {
    const friendly = friendlyBridgeError(error);
    if (friendly) return friendly;
  } catch {
    /* friendlyBridgeError 也失败时退回到原始错误码 */
  }
  return code || "未知错误";
};

const formatTime = (value: string | null | undefined): string => {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
};

/** 后端可能返回 0–1 的比例或 0–100 的百分数，统一成进度条百分比。 */
const normalizePercent = (value: number): number => {
  if (!Number.isFinite(value)) return 0;
  const percent = value <= 1 ? value * 100 : value;
  return Math.max(0, Math.min(100, Math.round(percent)));
};



export function XuexitongAutomationPanel({course,desktop,onEvent,compact=false}:{
  course:Course;desktop:boolean;onEvent:TaskRecorder;compact?:boolean;
}){
  const [browser,setBrowser]=useState<XuexitongBrowserStatus|null>(null);
  const [status,setStatus]=useState<XuexitongAutomationStatus|null>(null);
  const [logs,setLogs]=useState<XuexitongAutomationLogEntry[]>([]);
  const [entryUrl,setEntryUrl]=useState(COURSE_ENTRY_URL);
  const [autoDocument,setAutoDocument]=useState(true);
  const [browserConcurrency,setBrowserConcurrency]=useState(()=>{
    try{
      const saved=Number(window.localStorage.getItem("studyflow.xuexitong.browser-concurrency"));
      if(Number.isInteger(saved)&&saved>=1&&saved<=4)return saved;
    }catch{/* Fall back to the default. */}
    return 1;
  });
  useEffect(()=>{
    try{window.localStorage.setItem("studyflow.xuexitong.browser-concurrency",String(browserConcurrency));}
    catch{/* Preference remains available for this session. */}
  },[browserConcurrency]);
  const [quizMode,setQuizMode]=useState<"off"|"assist"|"auto">("auto");
const [taskMode,setTaskMode]=useState<XuexitongTaskMode>("all");
  const quizLocked=taskMode==="quiz";
  const [presets,setPresets]=useState<XuexitongSettings|null>(null);
  const [presetBusy,setPresetBusy]=useState(false);
  const [presetNotice,setPresetNotice]=useState("");
  const [busy,setBusy]=useState("");
  const [browserError,setBrowserError]=useState("");
  const [automationError,setAutomationError]=useState("");
  const [logsError,setLogsError]=useState("");
  const mounted=useRef(true);
  const presetsLoaded=useRef(false);
  const quizSelect=useRef<HTMLSelectElement|null>(null);
  // 用户手改过的 AI 表单不被后台刷新覆盖。
  const logsRef=useRef<HTMLDivElement|null>(null);

  const loadBrowser=useCallback(async()=>{
    if(!desktop){ setBrowserError("请在 Windows 桌面版中查看浏览器状态。"); return; }
    try{
      const next=await xuexitongBrowserStatus();
      if(!mounted.current) return;
      setBrowser(next); setBrowserError("");
    }catch(error){
      if(mounted.current) setBrowserError(describeError(error));
    }
  },[desktop]);

  const loadStatus=useCallback(async()=>{
    if(!desktop) return;
    try{
      const next=await xuexitongAutomationStatus();
      if(!mounted.current) return;
      setStatus(next); setAutomationError("");
    }catch(error){
      if(mounted.current) setAutomationError(describeError(error));
    }
  },[desktop]);

  const loadLogs=useCallback(async()=>{
    if(!desktop) return;
    try{
      const result=await xuexitongAutomationLogs(LOG_LIMIT);
      if(!mounted.current) return;
      setLogs(Array.isArray(result.entries)?result.entries:[]); setLogsError("");
    }catch(error){
      if(mounted.current) setLogsError(describeError(error));
    }
  },[desktop]);


  useEffect(()=>{
    mounted.current=true;
    return()=>{ mounted.current=false; };
  },[]);

  // WebView2 can restore a previously selected <select> value after mount.
  // The mode must show what the component will actually send (assist by default).
  useEffect(()=>{
    const sync=()=>{
      if(quizSelect.current&&quizSelect.current.value!==quizMode)quizSelect.current.value=quizMode;
    };
    sync();
    const timer=typeof window!=="undefined"?window.setTimeout(sync,60):undefined;
    return()=>{ if(timer!==undefined)window.clearTimeout(timer); };
  },[quizMode]);

  useEffect(()=>{
    if(!desktop) return;
    let live=true;
    void request<XuexitongSettings>({operation:"xuexitong.settings.get"})
      .then(value=>{
        if(!live||presetsLoaded.current) return;
        presetsLoaded.current=true;
        setPresets(value);
      })
      .catch(()=>{});
    return()=>{ live=false; };
  },[desktop]);

  useEffect(()=>{
    void loadBrowser(); void loadStatus(); void loadLogs();
  },[loadBrowser,loadStatus,loadLogs]);

  // 运行中保持高频刷新，空闲时也定期读取，避免完成状态停留在旧画面。
  const polling=desktop;
  useEffect(()=>{
    if(!polling) return;
    const timer=window.setInterval(()=>{ void loadStatus(); void loadLogs(); },POLL_INTERVAL_MS);
    return()=>{ window.clearInterval(timer); };
  },[polling,loadStatus,loadLogs]);

  useEffect(()=>{
    const node=logsRef.current;
    if(node) node.scrollTop=node.scrollHeight;
  },[logs]);


  const launch=async()=>{
    if(!desktop||busy) return;
    setBusy("launch"); setBrowserError("");
    const target=entryUrl.trim();
    try{
      const next=await xuexitongBrowserLaunch(target||undefined);
      if(mounted.current) setBrowser(next);
      onEvent("启动浏览器","success",next.message||"已请求启动浏览器");
    }catch(error){
      const text=describeError(error);
      if(mounted.current) setBrowserError(text);
      onEvent("启动浏览器","warning",text);
    }finally{
      if(mounted.current){ setBusy(""); void loadStatus(); }
    }
  };

  const openPage=async()=>{
    const target=entryUrl.trim();
    if(!desktop||busy||!target) return;
    setBusy("open"); setBrowserError("");
    try{
      const result=await xuexitongBrowserOpen(target);
      onEvent("打开课程页",result.opened?"success":"warning",result.opened?"已在浏览器打开课程页":"后端未确认打开",{courseId:course.course_id});
      void loadBrowser();
    }catch(error){
      const text=describeError(error);
      if(mounted.current) setBrowserError(text);
      onEvent("打开课程页","warning",text,{courseId:course.course_id});
    }finally{
      if(mounted.current) setBusy("");
    }
  };

  const closeBrowser=async()=>{
    if(!desktop||busy) return;
    setBusy("close"); setBrowserError("");
    try{
      const result=await xuexitongBrowserClose();
      onEvent("关闭浏览器",result.closed?"success":"warning",result.closed?"已关闭浏览器":"后端未确认关闭");
      void loadBrowser();
    }catch(error){
      const text=describeError(error);
      if(mounted.current) setBrowserError(text);
      onEvent("关闭浏览器","warning",text);
    }finally{
      if(mounted.current) setBusy("");
    }
  };

  const start=async()=>{
    if(!desktop||busy) return;
    setBusy("start"); setAutomationError(""); setLogsError("");
    try{
      if(presets){
        try{
          const saved=await request<XuexitongSettings>({operation:"xuexitong.settings.save",
            settings:{...presets}});
          setPresets(saved);
        }catch{/* 预设保存失败不阻断启动，本次仍以 options 为准。 */}
      }
      const result=await xuexitongAutomationStart({
        course_id:course.course_id,
        course_title:course.title,
        options:{auto_video:false,auto_document:autoDocument,
          quiz_mode:quizMode,task_mode:taskMode,
          concurrency:quizLocked?1:browserConcurrency,
          windowless:false,
          skip_completed:presets?.skip_completed??true,
          verify_after_run:presets?.verify_after_run??true},
      });
      onEvent("开始自动化","success","已启动浏览器自动化",{courseId:course.course_id,runId:result.run_id});
      await loadStatus(); await loadLogs();
    }catch(error){
      const text=describeError(error);
      if(mounted.current) setAutomationError(text);
      onEvent("开始自动化","warning",text,{courseId:course.course_id});
    }finally{
      if(mounted.current) setBusy("");
    }
  };

  const savePresets=async()=>{
    if(!desktop||presetBusy||!presets) return;
    setPresetBusy(true);setPresetNotice("");
    try{
      const saved=await request<XuexitongSettings>({operation:"xuexitong.settings.save",
        settings:{...presets}});
      setPresets(saved);
      setPresetNotice("参数预设已保存，后续任务会读取这些值。");
    }catch(error){
      setPresetNotice(describeError(error));
    }finally{
      setPresetBusy(false);
    }
  };

  const control=async(action:"pause"|"resume"|"stop")=>{
    if(!desktop||busy) return;
    setBusy(action); setAutomationError("");
    try{
      const result=await xuexitongAutomationControl(action,status?.run_id??undefined);
      onEvent(controlLabels[action],"success","已发送指令，当前状态 "+(result.state||"未知"),{
        courseId:course.course_id,runId:status?.run_id??undefined,
      });
      await loadStatus();
    }catch(error){
      const text=describeError(error);
      if(mounted.current) setAutomationError(text);
      onEvent(controlLabels[action],"warning",text,{courseId:course.course_id});
    }finally{
      if(mounted.current) setBusy("");
    }
  };

  const state=status?.state??"idle";
  const stateLabel=stateLabels[state]??state;
  const active=state==="running"||state==="paused"||state==="stopping";
  const percent=status?normalizePercent(status.task_progress):0;
  const taskLine=status&&status.task_total>0?status.task_index+"/"+status.task_total:"—";
  const media=status?.media??[];
  const mediaDone=media.filter(item=>item.state==="done").length;
  const chapters=status?.chapters??[];
  const chaptersDone=chapters.filter(item=>item.state==="done").length;
  const activeChapters=chapters.filter(item=>item.state==="running");

  return <section className="sf-xxt-auto" aria-label="学习通浏览器自动化">
    {compact?null:<div className="sf-xxt-auto-heading">
      <div>
        <h3>浏览器自动化</h3>
      </div>
      <button type="button" className="secondary" disabled={!desktop||!!busy}
        onClick={()=>{ void loadBrowser(); void loadStatus(); void loadLogs(); }}>刷新状态</button>
    </div>}

    <div className="sf-xxt-auto-block">
      <div className="sf-xxt-auto-block-head">
        <span>浏览器连接</span>
        <span className={"sf-xxt-auto-state"+(browser?.running?" busy":"")}>
          {browser?(browser.running?"已启动":"未启动"):"未知"}
        </span>
      </div>
      <p className="sf-muted">
        {browser
          ? (browser.running
              ? "端口 "+(browser.port||"—")+" · "+(browser.browser||"浏览器")
              : (browser.message||"尚未启动浏览器"))
          : (desktop?"正在读取浏览器状态…":"请在 Windows 桌面版中使用浏览器自动化。")}
      </p>
      {browser?.profile_dir&&<p className="sf-muted sf-xxt-auto-path">配置目录：{browser.profile_dir}</p>}
      <label className="sf-settings-line" htmlFor="xxt-auto-url">课程页地址
        <input id="xxt-auto-url" value={entryUrl} disabled={!desktop||!!busy}
          onChange={event=>setEntryUrl(event.target.value)} placeholder={COURSE_ENTRY_URL}/>
      </label>
      <div className="actions">
        <button type="button" disabled={!desktop||!!busy} onClick={()=>void launch()}>启动浏览器</button>
        <button type="button" className="secondary" disabled={!desktop||!!busy||!entryUrl.trim()}
          onClick={()=>void openPage()}>打开课程页</button>
        <button type="button" className="secondary" disabled={!desktop||!!busy}
          onClick={()=>void closeBrowser()}>关闭浏览器</button>
      </div>
      {browserError&&<p className="sf-xxt-auto-error" role="status">{browserError}</p>}
    </div>

    <div className="sf-xxt-auto-block">
      <div className="sf-xxt-auto-block-head">
        <span>自动学习</span>
        <span className={"sf-xxt-auto-state"+(active?" busy":"")}>{stateLabel}</span>
      </div>
      <div className="sf-xxt-auto-settings">
        <label htmlFor="xxt-auto-quiz">答题模式
          <select id="xxt-auto-quiz" ref={quizSelect} autoComplete="off"
            value={quizMode} data-mode={quizMode} disabled={!desktop||!!busy||active}
            onChange={event=>setQuizMode(event.target.value as "off"|"assist"|"auto")}>
            <option value="off">关闭</option>
            <option value="assist">仅填答案（暂时保存）</option>
            <option value="auto">填写并提交</option>
          </select>
        </label>
        <label htmlFor="xxt-auto-task">任务类型
          <select id="xxt-auto-task" autoComplete="off" value={taskMode} disabled={!desktop||!!busy||active}
            onChange={event=>setTaskMode(event.target.value as XuexitongTaskMode)}>
            <option value="all">全部其它任务</option>
            <option value="document">仅文档</option>
            <option value="quiz">习题</option>
          </select>
        </label>
        <label htmlFor="xxt-auto-concurrency">独立章节并发
          <select id="xxt-auto-concurrency" autoComplete="off"
            value={quizLocked?1:browserConcurrency}
            title={quizLocked?"含习题的任务固定单标签，避免平台判定多次登录":undefined}
            disabled={!desktop||active||quizLocked}
            onChange={event=>setBrowserConcurrency(Number(event.target.value))}>
            <option value={1}>1</option><option value={2}>2</option>
            <option value={3}>3</option><option value={4}>4</option>
          </select>
        </label>
      </div>
      {taskMode==="all"&&<p className="sf-muted">
        视频与音频请用「本地心跳（无浏览器）」；这里处理文档、测验等其它任务，测验会自动串行作答。
      </p>}
      <div className="sf-xxt-auto-checks">
        <label className="sf-xxt-auto-check">
          <input type="checkbox" checked={autoDocument} disabled={!desktop||!!busy||active}
            onChange={event=>setAutoDocument(event.target.checked)}/>自动阅读文档
        </label>
        <label className="sf-xxt-auto-check">
          <input type="checkbox" checked={presets?.skip_completed??true}
            disabled={!desktop||!presets||presetBusy||active}
            onChange={event=>setPresets(previous=>previous?{...previous,skip_completed:event.target.checked}:previous)}/>
          跳过服务器确认已完成的任务
        </label>
        <label className="sf-xxt-auto-check">
          <input type="checkbox" checked={presets?.verify_after_run??true}
            disabled={!desktop||!presets||presetBusy||active}
            onChange={event=>setPresets(previous=>previous?{...previous,verify_after_run:event.target.checked}:previous)}/>
          任务结束后核验
        </label>
      </div>
      <div className="sf-xxt-auto-actions">
        <div className="actions">
          <button type="button" disabled={!desktop||!!busy||active} onClick={()=>void start()}>开始自动化</button>
          <button type="button" className="secondary" disabled={!desktop||!!busy||state!=="running"}
            title="暂停任务" aria-label="暂停任务"
            onClick={()=>void control("pause")}>暂停</button>
          <button type="button" className="secondary" disabled={!desktop||!!busy||state!=="paused"}
            title="继续任务" aria-label="继续任务"
            onClick={()=>void control("resume")}>继续</button>
          <button type="button" className="secondary" disabled={!desktop||!!busy||!active}
            onClick={()=>void control("stop")}>停止</button>
        </div>
        <button type="button" className="secondary sf-xxt-auto-preset-save"
          title="保存后供后续任务读取"
          disabled={!desktop||!presets||presetBusy||active}
          onClick={()=>void savePresets()}>{presetBusy?"保存中…":"保存参数预设"}</button>
      </div>
      {presetNotice&&<p className="sf-xxt-auto-preset-note" role="status">{presetNotice}</p>}
      {automationError&&<p className="sf-xxt-auto-error" role="status">{automationError}</p>}
    </div>

    <div className="sf-xxt-auto-block">
      <div className="sf-xxt-auto-block-head">
        <span>运行状态</span>
        <span className="sf-muted">{status?.message||(status?"":"尚未启动")}</span>
      </div>
      <dl className="sf-xxt-auto-fields">
        <div><dt>状态</dt><dd>{stateLabel}</dd></div>
        <div><dt>课程</dt><dd>{status?.course_title||course.title||"未选择"}</dd></div>
        <div><dt>章节</dt><dd>{status?.chapter_title||"未进入章节"}</dd></div>
        <div><dt>任务</dt><dd>{taskLine}{status?.task_kind?" · "+(TASK_KIND_LABELS[status.task_kind]??status.task_kind):""}</dd></div>
      </dl>
      <div className="sf-xxt-auto-progress" role="progressbar" aria-label="当前任务进度"
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <span style={{width:percent+"%"}}/>
      </div>
      <p className="sf-muted">{percent}%</p>
      {media.length>0&&<div className="sf-xxt-media" aria-label="视频与音频进度">
        <div className="sf-xxt-media-head">
          <span>视频 / 音频进度</span>
          <span className="sf-muted">{mediaDone}/{media.length} 已完成</span>
        </div>
        <ul className="sf-xxt-media-list">
          {media.map(item=>{
            const value=normalizePercent(item.progress);
            const kindLabel=item.kind==="audio"?"音频":"视频";
            const name=item.label||item.chapter||"媒体任务";
            return <li key={item.id} className={"sf-xxt-media-item kind-"+(item.kind||"video")+" state-"+(item.state||"running")}>
              <div className="sf-xxt-media-meta">
                <span className="sf-xxt-media-kind">{kindLabel}</span>
                <span className="sf-xxt-media-label" title={item.chapter?item.chapter+" · "+name:name}>{name}</span>
                {item.chapter&&<span className="sf-xxt-media-chapter" title={item.chapter}>{item.chapter}</span>}
                <span className="sf-xxt-media-percent">{value}%</span>
              </div>
              <div className="sf-xxt-media-bar" role="progressbar"
                aria-label={name+"进度"} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value}>
                <span style={{width:value+"%"}}/>
              </div>
            </li>;
          })}
        </ul>
      </div>}
      {chapters.length>0&&<div className="sf-xxt-chapters" aria-label="章节并发进度">
        <div className="sf-xxt-media-head">
          <span>进行中章节{status?.concurrency&&status.concurrency>1?" · "+status.concurrency+" 路并发":""}</span>
          <span className="sf-muted">{chaptersDone}/{chapters.length} 已完成</span>
        </div>
        {activeChapters.length===0
          ?<p className="sf-muted sf-xxt-chapter-empty">
            {status?.state==="running"?"当前没有正在执行的章节，等待调度…":"当前没有正在执行的章节。"}
          </p>
          :<div className="sf-xxt-chapter-grid">
          {activeChapters.map(item=>{
            const value=normalizePercent(item.progress);
            const stateText=chapterStateLabels[item.state]??item.state;
            const taskLine=item.task_total>0?"任务点 "+item.task_index+"/"+item.task_total:"尚无任务点";
            const mediaLine=item.media_total>0?"媒体 "+item.media_done+"/"+item.media_total:"";
            return <article key={item.id}
              className={"sf-xxt-chapter state-"+(item.state||"pending")}>
              <div className="sf-xxt-chapter-head">
                <span className="sf-xxt-chapter-index" aria-hidden="true">{item.index||"·"}</span>
                <strong title={item.title}>{item.title||("第 "+item.index+" 章")}</strong>
                <span className="sf-xxt-chapter-state">{stateText}</span>
              </div>
              <div className="sf-xxt-chapter-meta">
                <span>{taskLine}</span>
                {mediaLine&&<span>{mediaLine}</span>}
                <span className="sf-xxt-chapter-percent">{value}%</span>
              </div>
              {item.message&&<small className="sf-xxt-chapter-note" title={item.message}>{item.message}</small>}
              <div className="sf-xxt-chapter-bar" role="progressbar"
                aria-label={(item.title||("第 "+item.index+" 章"))+"进度"}
                aria-valuemin={0} aria-valuemax={100} aria-valuenow={value}>
                <span style={{width:value+"%"}}/>
              </div>
            </article>;
          })}
          </div>}
      </div>}
      <div className="sf-xxt-auto-stats">
        <span><b>{status?.stats.chapters_done??0}</b>章节完成</span>
        <span><b>{status?.stats.tasks_done??0}</b>任务完成</span>
        <span><b>{status?.stats.quizzes_done??0}</b>测验/练习</span>
        <span><b>{status?.stats.skipped??0}</b>跳过</span>
      </div>
      <div className={`sf-xxt-cleanup-status sf-xxt-cleanup-status--${status?.cleanup?.state||"none"}`} role="status">
        <strong>课程文件自动清理</strong>
        <span>{status?.cleanup?.state==="recycled"
          ?`已移入回收站 · ${status.cleanup.files??0} 个文件`
          :status?.cleanup?.state==="failed"?`清理失败：${status.cleanup.reason||"未知原因"}`
          :status?.cleanup?.state==="skipped"?`已跳过：${status.cleanup.reason||"无法安全判定归属"}`
          :status?.cleanup?.reason||"课程完成并经平台确认后自动处理"}</span>
      </div>
      {status?.run_id&&<p className="sf-muted sf-xxt-auto-path">
        运行号 {status.run_id} · 开始 {formatTime(status.started_at)}
        {status.finished_at?" · 结束 "+formatTime(status.finished_at):""}
      </p>}
    </div>

    <div className="sf-xxt-auto-block">
      <div className="sf-xxt-auto-block-head">
        <span>运行日志</span>
        <span className="sf-muted">{logs.length} 条</span>
      </div>
      {logsError&&<p className="sf-xxt-auto-error" role="status">{logsError}</p>}
      <div className="sf-xxt-auto-logs" ref={logsRef} aria-live="polite">
        {logs.length===0
          ? <p className="sf-muted">暂无日志。</p>
          : logs.map((entry,index)=><p key={entry.at+"-"+index}
              className={"sf-xxt-auto-log level-"+(entry.level||"info")}>
              <time>{formatTime(entry.at)}</time><span>{entry.message}</span>
            </p>)}
      </div>
    </div>
  </section>;
}
