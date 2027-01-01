// 统一课程工作台内已接线的本地任务面板；沿用现有自定义后端模块。
// 通过 frontend/src/bridge.ts 的 IPC 访问 Tauri 长驻 Python Sidecar。
// 本组件只显示本地任务与服务器返回值，不把本地申报计为平台已完成。
import {useCallback,useEffect,useRef,useState} from "react";
import type {Course} from "../types";
import {friendlyBridgeError,request,xuexitongCleanupStatus,type XuexitongCleanupStatus,type XuexitongSettings} from "../bridge";
import {XuexitongPlatformPendingOverview} from "./XuexitongPlatformPendingOverview";
import "./XuexitongHeartbeatPanel.css";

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

const stateLabels:Record<string,string>={
  pending:"排队中",not_started:"未启动",running:"运行中",paused:"已暂停",succeeded:"服务端已确认",
  failed:"失败",stopped:"已停止",interrupted:"中断待续"
};

const formatDuration=(seconds:number):string=>{
  const safe=Math.max(0,Math.floor(Number.isFinite(seconds)?seconds:0));
  return `${Math.floor(safe/60)}:${String(safe%60).padStart(2,"0")}`;
};
const localPercent=(task:HeartbeatTaskView):number|null=>
  task.duration>0&&Number.isFinite(task.playing_time)&&Number.isFinite(task.duration)
    ?Math.max(0,Math.min(100,Math.round(task.playing_time/task.duration*100)))
    :null;

const sendLabels:Record<string,string>={
  confirmed:"服务端确认",reported:"已发出未确认",forbidden:"风控拒绝(403)",
  captcha:"触发验证码",session_expired:"会话失效",protocol_error:"响应异常",
  http_error:"HTTP 错误",network_error:"网络异常",invalid_target:"参数无效","":"尚未发送"
};

function serverEvidence(task:HeartbeatTaskView):{tone:string;label:string;detail:string}{
  if(task.server_confirmed)return {tone:"confirmed",label:"服务端已确认完成",detail:"平台已返回完成确认"};
  const state=task.last_send_state;
  if(!state)return {tone:"pending",label:"尚未获得服务端结果",detail:"还没有发送进度心跳"};
  if(state==="reported")return {tone:"pending",label:"服务端未确认完成",detail:"请求已返回，平台尚未给出完成确认"};
  if(["forbidden","captcha","session_expired"].includes(state))
    return {tone:"blocked",label:"服务端拒绝确认",detail:sendLabels[state]||state};
  return {tone:"unknown",label:"服务端状态待核实",detail:sendLabels[state]||state};
}

export function XuexitongHeartbeatPanel({course,desktop}:{
  course:Course;desktop:boolean;
}){
  const [speed,setSpeed]=useState(1);
  const [jobs,setJobs]=useState(2);
  // Only explicit course-level edits may override a newer global saved setting.
  const speedEdited=useRef(false);
  const jobsEdited=useRef(false);
  const [instant,setInstant]=useState(false);
  const [mediaType,setMediaType]=useState<"all"|"Video"|"Audio">("all");
  const [status,setStatus]=useState<HeartbeatStatus|null>(null);
  const [cleanupStatus,setCleanupStatus]=useState<XuexitongCleanupStatus|null>(null);
  const [logs,setLogs]=useState<HeartbeatLog[]>([]);
  const [message,setMessage]=useState("");
  const [statusError,setStatusError]=useState("");
  const [lastRefreshAt,setLastRefreshAt]=useState<number|null>(null);
  const [dockedScroll,setDockedScroll]=useState<{left:number;width:number;visible:boolean}>({left:0,width:0,visible:false});
  const [logsUnavailable,setLogsUnavailable]=useState(false);
  const [busy,setBusy]=useState(false);
  const refreshInFlight=useRef(new Set<number>());
  const logsInFlight=useRef(new Map<number,string>());
  const tableScrollRef=useRef<HTMLDivElement|null>(null);
  const dockedScrollRef=useRef<HTMLDivElement|null>(null);
  const dockedScrollContentRef=useRef<HTMLDivElement|null>(null);
  const activeRunId=useRef("");
  const courseRevision=useRef(0);
  const selectedCourse=useRef(course.course_id);
  selectedCourse.current=course.course_id;

  const refresh=useCallback(async()=>{
    // A slow response for course A must never block the first refresh for course B.
    // Guard each polling generation independently, including A -> B -> A navigation.
    const revision=courseRevision.current;
    if(refreshInFlight.current.has(revision))return;
    refreshInFlight.current.add(revision);
    const isCurrent=()=>courseRevision.current===revision&&selectedCourse.current===course.course_id;
    try{
      // Status is authoritative. A failed or slow *log* request must not
      // hold up fresh task state or leave obsolete action controls enabled.
      const nextStatus=await request<HeartbeatStatus>({
        operation:"xuexitong.heartbeat.status",course_id:course.course_id
      });
      if(!isCurrent())return;
      if(nextStatus.course_key!==course.course_id)throw new Error("INVALID_IPC_RESPONSE");
      setStatus(nextStatus);
      setStatusError("");
      setLastRefreshAt(Date.now());
      if(typeof xuexitongCleanupStatus==="function"){
        void xuexitongCleanupStatus(course.course_id).then(nextCleanup=>{
          if(isCurrent())setCleanupStatus(nextCleanup);
        }).catch(()=>{});
      }
      if(activeRunId.current!==nextStatus.run_id){
        activeRunId.current=nextStatus.run_id;
        setLogs([]);
      }
      // Keep at most one log read per run and course generation. A new run
      // can still fetch its own logs even when an older log read is stuck.
      if(logsInFlight.current.get(revision)!==nextStatus.run_id){
        const requestedRun=nextStatus.run_id;
        logsInFlight.current.set(revision,requestedRun);
        void request<{ok:boolean;events:HeartbeatLog[]}>({
          operation:"xuexitong.heartbeat.logs",limit:30,course_id:course.course_id
        }).then(nextLogs=>{
          if(!isCurrent()||activeRunId.current!==requestedRun)return;
          setLogs(requestedRun?(nextLogs.events||[]).filter(entry=>entry.run_id===requestedRun):[]);
          setLogsUnavailable(false);
        }).catch(()=>{
          if(!isCurrent()||activeRunId.current!==requestedRun)return;
          setLogs([]);
          setLogsUnavailable(true);
        }).finally(()=>{
          if(logsInFlight.current.get(revision)===requestedRun)
            logsInFlight.current.delete(revision);
        });
      }
    }catch(error){
      if(isCurrent()){
        activeRunId.current="";
        setStatus(null);
        setLogs([]);
        setStatusError(friendlyBridgeError(error));
      }
    }finally{refreshInFlight.current.delete(revision);}
  },[course.course_id]);

  useEffect(()=>{
    courseRevision.current++;
    activeRunId.current="";
    setStatus(null);setLogs([]);setMessage("");
    setLastRefreshAt(null);
    setCleanupStatus(null);
    setStatusError("");setLogsUnavailable(false);
    if(desktop)void refresh();
    // React's Node-based test renderer has no window. The desktop app does.
    if(typeof window==="undefined"||!desktop)return ()=>{courseRevision.current++;};
    const timer=window.setInterval(()=>{void refresh();},2000);
    return ()=>{
      courseRevision.current++;
      window.clearInterval(timer);
    };
  },[refresh,desktop]);

  // Keep a second horizontal scrollbar docked to the window. The table's
  // native scrollbar is hidden, while both scroll positions remain linked so
  // mouse, keyboard, and trackpad scrolling keep the same horizontal offset.
  useEffect(()=>{
    if(typeof window==="undefined"||!desktop||!status?.tasks?.length){
      setDockedScroll({left:0,width:0,visible:false});
      return;
    }
    const table=tableScrollRef.current;
    const dock=dockedScrollRef.current;
    const content=dockedScrollContentRef.current;
    if(!table||!dock||!content)return;
    let frame=0;
    const update=()=>{
      frame=0;
      const rect=table.getBoundingClientRect();
      const maxWidth=Math.max(0,window.innerWidth-16);
      const left=Math.max(8,Math.min(rect.left,maxWidth));
      const width=Math.max(0,Math.min(rect.width,maxWidth-left));
      content.style.width=`${table.scrollWidth}px`;
      dock.scrollLeft=table.scrollLeft;
      const visible=table.scrollWidth>table.clientWidth+1&&width>0;
      setDockedScroll(previous=>
        previous.left===left&&previous.width===width&&previous.visible===visible
          ?previous
          :{left,width,visible});
    };
    const schedule=()=>{if(!frame)frame=window.requestAnimationFrame(update);};
    const fromTable=()=>{if(dock.scrollLeft!==table.scrollLeft)dock.scrollLeft=table.scrollLeft;};
    const fromDock=()=>{if(table.scrollLeft!==dock.scrollLeft)table.scrollLeft=dock.scrollLeft;};
    table.addEventListener("scroll",fromTable,{passive:true});
    dock.addEventListener("scroll",fromDock,{passive:true});
    window.addEventListener("resize",schedule,{passive:true});
    window.addEventListener("scroll",schedule,{passive:true});
    const observer=typeof ResizeObserver!=="undefined"?new ResizeObserver(schedule):null;
    observer?.observe(table);
    update();
    return ()=>{
      if(frame)window.cancelAnimationFrame(frame);
      table.removeEventListener("scroll",fromTable);
      dock.removeEventListener("scroll",fromDock);
      window.removeEventListener("resize",schedule);
      window.removeEventListener("scroll",schedule);
      observer?.disconnect();
    };
  },[status?.task_count,desktop]);

  useEffect(()=>{
    if(!desktop)return;
    let active=true;
    void request<XuexitongSettings>({operation:"xuexitong.settings.get"})
      .then(settings=>{
        if(active){
          if(!speedEdited.current)setSpeed(settings.playback_speed);
          if(!jobsEdited.current)setJobs(settings.concurrency);
        }
      }).catch(()=>{});
    return ()=>{active=false;};
  },[desktop]);

  const validConfig=Number.isFinite(speed)&&speed>=0.25&&speed<=2
    &&Number.isInteger(jobs)&&jobs>=1&&jobs<=8;
  // Do not expose controls for a previous course during navigation.
  const currentStatus=status?.course_key===course.course_id?status:null;
  const refreshLabel=statusError
    ?`更新失败 · ${statusError}`
    :lastRefreshAt
      ?`最后成功更新 ${new Date(lastRefreshAt).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",second:"2-digit"})}`
      :"正在读取状态…";
  const control=async(action:"start"|"pause"|"resume"|"stop")=>{
    if(busy||!desktop)return;
    const actionCourse=course.course_id;
    setBusy(true);setMessage("");
    try{
      if(action==="start"){
        if(!validConfig)throw new Error("XUEXITONG_INVALID_PARAMETER");
        // Fresh preset is authoritative for fields this course view did not edit.
        const latest=await request<XuexitongSettings>({operation:"xuexitong.settings.get"});
        const launchSpeed=speedEdited.current?speed:latest.playback_speed;
        const launchJobs=jobsEdited.current?jobs:latest.concurrency;
        if(speedEdited.current||jobsEdited.current){
          const persisted=await request<XuexitongSettings>({
            operation:"xuexitong.settings.save",
            settings:{...latest,playback_speed:launchSpeed,concurrency:launchJobs},
          });
          if(persisted.playback_speed!==launchSpeed||persisted.concurrency!==launchJobs)
            throw new Error("INVALID_IPC_RESPONSE");
          speedEdited.current=false;
          jobsEdited.current=false;
        }
        setSpeed(launchSpeed);setJobs(launchJobs);
        await request<{ok:boolean;run_id:string}>({
          operation:"xuexitong.heartbeat.start",course_id:actionCourse,
          speed:launchSpeed,jobs:launchJobs,instant_complete:instant,
          ...(mediaType!=="all"?{dtype:mediaType}:{}),
        });
        if(selectedCourse.current===actionCourse)setMessage("本地任务已启动，实际完成状态以平台核验为准。");
      }else{
        const runId=currentStatus?.run_id;
        if(!runId)throw new Error("XUEXITONG_RUN_ID_REQUIRED");
        if(action==="pause"){
          await request<{ok:boolean}>({operation:"xuexitong.heartbeat.pause",run_id:runId});
        }else if(action==="resume"){
          await request<{ok:boolean}>({operation:"xuexitong.heartbeat.resume",run_id:runId});
        }else{
          await request<{ok:boolean}>({operation:"xuexitong.heartbeat.stop",run_id:runId});
        }
      }
      await refresh();
    }catch(error){
      if(selectedCourse.current===actionCourse)setMessage(friendlyBridgeError(error));
    }finally{setBusy(false);}
  };

  const running=Boolean(currentStatus?.running);
  const paused=Boolean(currentStatus?.paused);
  const tasks=currentStatus?.tasks||[];
  const queue=currentStatus?.queue;
  const controls=currentStatus?.queue_controls;
  const stateTone=statusError?"error":!currentStatus?"waiting":running?(paused?"paused":"running"):"idle";
  const runSummary=statusError?"后台状态暂不可用，已隐藏过期数据":
    !currentStatus?(desktop?"正在读取本机任务状态":"仅桌面端可运行"):
    running
      ?`${paused?"任务已暂停":"正在运行"}${queue?` · ${queue.active_chapters} 个章节进行中`:""}${queue?.pending_tasks?` · ${queue.pending_tasks} 个任务待处理`:""}`
      :tasks.length?"上次任务已结束，可重新开始":"参数已就绪，点击开始";
  const emptyMessage=statusError?"本机任务记录暂不可用，请刷新重试。":
    !currentStatus?(desktop?"正在读取本机任务记录…":"请在桌面端查看本机任务记录。"):
    "暂无任务记录。开始刷课后，章节进度会显示在这里。";

  return <section className="sf-platform-settings-view sf-xxt-runtime" aria-label="学习通任务概览">
    <section className="sf-xxt-command" aria-label="本地任务运行">
      <div className="sf-xxt-command-head">
        <div className="sf-xxt-run-identity">
          <span className={`sf-xxt-run-dot sf-xxt-run-dot--${stateTone}`} aria-hidden="true"/>
          <div>
            <h4 className="sf-xxt-section-heading">本地任务运行</h4>
            <p className="sf-xxt-run-summary" role="status">{runSummary}</p>
          </div>
        </div>
        <div className="sf-actions actions">
          <button type="button" className={running?"secondary":"primary"} disabled={busy||!desktop||running||!validConfig||Boolean(statusError)} onClick={()=>void control("start")}>开始</button>
          <button type="button" className={running&&!paused?"primary":"secondary"} disabled={busy||!desktop||!controls?.pause} onClick={()=>void control("pause")}>暂停</button>
          <button type="button" className={paused?"primary":"secondary"} disabled={busy||!desktop||!controls?.resume} onClick={()=>void control("resume")}>继续</button>
          <button type="button" className="secondary sf-xxt-stop" disabled={busy||!desktop||!controls?.stop} onClick={()=>void control("stop")}>停止</button>
        </div>
      </div>

      <div className="sf-settings-row">
        <label>任务类型
          <select value={mediaType} disabled={running||busy||!desktop}
            onChange={event=>setMediaType(event.target.value as "all"|"Video"|"Audio")}>
            <option value="all">视频 + 音频</option>
            <option value="Video">仅视频</option>
            <option value="Audio">仅音频</option>
          </select>
        </label>
        <label>播放速度
          <input type="number" min={0.25} max={2} step={0.25} value={speed}
            disabled={running||busy||!desktop}
            onChange={event=>{speedEdited.current=true;setSpeed(Number(event.target.value));}}/>
        </label>
        <label>并发章节
          <input type="number" min={1} max={8} step={1} value={jobs}
            disabled={running||busy||!desktop}
            onChange={event=>{jobsEdited.current=true;setJobs(Number(event.target.value));}}/>
        </label>
      </div>

      <details className="sf-xxt-advanced">
        <summary>更多设置</summary>
        <div className="sf-xxt-advanced-body">
          <label className="sf-check">
            <input type="checkbox" checked={instant} disabled={running||busy||!desktop}
              onChange={event=>setInstant(event.target.checked)}/>
            首包申报整段完成
          </label>
          <p className="sf-hint">本地计时不代表平台已确认完成；开始前会读取最新预设，只保留本页主动修改的参数。</p>
        </div>
      </details>

      {message?<p className="sf-message">{message}</p>:null}
      {statusError?<p className="sf-xxt-alert" role="alert">后台状态待核实，已隐藏过期数据；请刷新后操作。{statusError}</p>:null}
    </section>

    <div className="sf-xxt-summary">
      <XuexitongPlatformPendingOverview key={course.course_id+":"+desktop} courseId={course.course_id} desktop={desktop}/>
      <dl className="sf-stat-grid" aria-label="本地运行概览">
        <div><dt>运行状态</dt><dd>{statusError?"状态待核实":!currentStatus?"尚未读取":running?(paused?"已暂停":"运行中"):tasks.length?"历史记录（未运行）":"空闲"}</dd></div>
        <div><dt>正在运行章节</dt><dd>{queue?`${queue.active_chapters} / ${queue.total_chapters}`:"—"}</dd></div>
        <div><dt>排队任务</dt><dd>{queue?queue.pending_tasks:"—"}</dd></div>
      </dl>
    </div>
    <div className={`sf-xxt-cleanup-status sf-xxt-cleanup-status--${cleanupStatus?.state||"none"}`} role="status">
      <strong>课程文件自动清理</strong>
      <span>{cleanupStatus?.state==="recycled"
        ?`已移入回收站 · ${cleanupStatus.files??0} 个文件`
        :cleanupStatus?.state==="failed"?`清理失败：${cleanupStatus.reason||"未知原因"}`
        :cleanupStatus?.state==="skipped"?`已跳过：${cleanupStatus.reason||"无法安全判定归属"}`
        :cleanupStatus?.reason||"课程完成并经平台确认后自动处理，未确认时不会清理"}</span>
    </div>

    <>
    <section className="sf-xxt-records" aria-label="任务记录">
      <div className="sf-xxt-records-head">
        <div className="sf-xxt-records-title">
          <h4 className="sf-xxt-section-heading">任务记录 <span>本机记录 · {currentStatus?tasks.length:"—"} 项</span></h4>
          <small className={`sf-xxt-refresh-meta${statusError?" sf-xxt-refresh-meta--error":""}`} role="status">{refreshLabel}</small>
        </div>
        <button type="button" className="secondary sf-xxt-refresh" aria-label="刷新本地运行状态"
          disabled={busy||!desktop} onClick={()=>void refresh()}>刷新</button>
      </div>
      {tasks.length===0?<div className="sf-xxt-empty" role="status">{emptyMessage}</div>:
      <div ref={tableScrollRef} className="sf-xxt-table-scroll" role="region" aria-label="学习通任务状态表" tabIndex={0}>
      <table className="sf-task-table" aria-label="心跳任务状态">
        <thead><tr><th>任务与章节</th><th>运行状态</th><th>本地计时（非平台进度）</th><th>学习通返回状态 · 服务端核验结果</th></tr></thead>
        <tbody>
          {tasks.map(task=>{
            const percent=localPercent(task);
            return <tr key={task.task_id}>
              <td><strong>{task.title||task.task_id}</strong><small className="sf-xxt-task-chapter">{task.chapter||"未知章节"}</small></td>
              <td><span className={`sf-xxt-task-state sf-xxt-task-state--${task.state}`}>{stateLabels[task.state]||task.state}</span></td>
              <td>
                <div className="sf-xxt-local-time">
                  <span>{formatDuration(task.playing_time)} / {task.duration>0?formatDuration(task.duration):"未知"}</span>
                  <span>{percent===null?"—":`${percent}%`}</span>
                </div>
                {percent!==null?<div className="sf-xxt-progress" role="progressbar"
                  aria-label={`本地计时：${task.title||task.task_id}`}
                  aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
                  <span style={{width:`${percent}%`}}/>
                </div>:<small className="sf-xxt-progress-unknown">时长未知，暂不显示进度</small>}
                <small className="sf-xxt-task-chapter">本地记录 · 已发送 {task.sent_count} 次</small>
              </td>
              <td>
                {(()=>{const evidence=serverEvidence(task);return <>
                <strong className={`sf-xxt-server-status sf-xxt-server-status--${evidence.tone}`}>{evidence.label}</strong>
                <small className="sf-xxt-task-chapter">
                  {evidence.detail}
                  {task.server_play_time>0?` · 平台返回 ${formatDuration(task.server_play_time)}`:""}
                </small>
                </>;})()}
              </td>
            </tr>;
          })}
        </tbody>
      </table>
      </div>}
      {tasks.length>0?<div ref={dockedScrollRef} className="sf-xxt-docked-scroll" role="scrollbar"
        aria-label="固定任务表横向滚动条" tabIndex={0}
        style={{left:dockedScroll.left,width:dockedScroll.width,visibility:dockedScroll.visible?"visible":"hidden"}}>
        <div ref={dockedScrollContentRef} aria-hidden="true" />
      </div>:null}
    </section>

    <details className="sf-xxt-run-diagnostics">
      <summary>运行详情</summary>
      <dl className="sf-xxt-run-details">
        <div><dt>排队章节</dt><dd>{queue?.queued_chapters??"—"}</dd></div>
        <div><dt>本地已申报</dt><dd>{currentStatus?.heartbeats.sent??"—"}</dd></div>
        <div><dt>服务端确认</dt><dd>{currentStatus?.heartbeats.server_confirmed??"—"}</dd></div>
        <div><dt>任务数</dt><dd>{currentStatus?.task_count??"—"}</dd></div>
        <div><dt>当前配置</dt><dd>{running&&currentStatus?`${currentStatus.config.speed}x / ${currentStatus.config.jobs} 并发`:"—"}</dd></div>
        <div><dt>运行 ID</dt><dd>{currentStatus?.run_id||"—"}</dd></div>
      </dl>
    </details>

    <details className="sf-xxt-log">
      <summary>运行日志（最近 {logs.length} 条）{logsUnavailable?" · 日志暂不可用":""}</summary>
      <ul className="sf-log-list">
        {logs.map((entry,index)=><li key={`${entry.event}-${entry.at}-${index}`}>
          {entry.event}{entry.end_reason?` · ${String(entry.end_reason)}`:""}
          {entry.state?` · ${String(entry.state)}`:""}
        </li>)}
      </ul>
    </details>
    </>
  </section>;
}
