import {cleanContext,executionEvents,storedActivity,filterActivity,activityResultLabels,type ActivityFilter,type ActivityEntry,type EventContext,type EventResult} from "./activity";
import {ActivityFilterBar} from "./ui/ActivityFilterBar";
import {XuexitongLoginPanel,XuexitongCourseDetailPanel,XuexitongSettingsPanel} from "./components/XuexitongPanels";
import {XuexitongAutomationPanel} from "./components/XuexitongAutomationPanel";
import {XuexitongHeartbeatPanel} from "./components/XuexitongHeartbeatPanel";
import {useCallback,useEffect,useMemo,useRef,useState} from "react";
import {
  Activity,ArrowLeft,BookOpen,CheckCircle2,ChevronRight,CircleGauge,
  History,ListChecks,ListTree,Search,X
} from "lucide-react";
import {initialPlatforms} from "./platforms";
import {invalidateCourseSync,newCourseSyncCheckpoint,shouldStartCourseSync} from "./courseAutoSync";
import {CacheSettingsPanel} from "./components/CacheSettingsPanel";
import {UpdatePanel} from "./components/UpdatePanel";
import {ReleaseNotesDialog} from "./ui/ReleaseNotesDialog";
import {useReleaseChangelog} from "./useReleaseChangelog";
import {PrismxxtConsentGate} from "./components/prismxxtConsentGate";
import {fetchStatuses,fetchCoursesFromDesktop,friendlyBridgeError,isWindowsDesktop,xuexitongAutomationStatus,type XuexitongSessionAccount} from "./bridge";
import {AccountDialog} from "./components/AccountDialog";
import {useAccountProfile} from "./components/AccountProfile";
import type {Course,Platform,PlatformState} from "./types";
import {AppShell,type Page} from "./ui/AppShell";
import {presentCourse,courseMetric,platformNames,selectedSessionCourse,platformProgressOverview} from "./presentation";
import {CourseCard} from "./ui/CourseCard";
import {CourseThumb} from "./ui/CourseThumb";
import {PlatformCard} from "./ui/PlatformCard";
import {platformInfo} from "./ui/registry";
import {useAppearance} from "./ui/useAppearance";
import {ThemeModeSelector} from "./ui/ThemeModeSelector";
import {SkinModeSelector} from "./ui/SkinModeSelector";
import {ThemeAccentPicker} from "./ui/ThemeAccentPicker";
import {WallpaperPicker} from "./ui/WallpaperPicker";
import {Switch} from "./ui/Switch";
import {EmptyState} from "./ui/EmptyState";
import {ConfirmDialog} from "./ui/ConfirmDialog";
import {SettingsDialog} from "./ui/SettingsDialog";
import {GlobalSettingsModal,type GlobalSettingsTab} from "./ui/GlobalSettingsModal";
import {XuexitongAiSettingsPanel} from "./components/XuexitongAiSettingsPanel";
import {AboutOpenSourcePanel} from "./ui/AboutOpenSourcePanel";
import {notifyTaskFinished} from "./notifications";

const ACTIVITY_KEY="studyflow.activity.v1";
const PLATFORM_LOGIN_EXPANDED_KEY="studyflow.nav.platform-login-expanded";
const RECENT_COURSES_KEY="studyflow.courses.recent";
type CourseSyncPhase="idle"|"syncing"|"synced"|"failed";
type PlatformSettingsSection="account"|"parameters"|"advanced";
type CourseSyncFeedback={phase:CourseSyncPhase;error:string;lastSuccessAt:number|null;lastAttemptAt:number|null;stale:boolean};
type RecentCourseVisit={platform:Platform;course_id:string;at:number};
function readPlatformLoginExpanded():Record<Platform,boolean>{
  try{
    const saved=JSON.parse(window.localStorage.getItem(PLATFORM_LOGIN_EXPANDED_KEY)||"{}");
    return {xuexitong:saved.xuexitong===true};
  }catch{return {xuexitong:false};}
}

function readRecentCourses():RecentCourseVisit[]{
  try{
    const saved=JSON.parse(window.localStorage.getItem(RECENT_COURSES_KEY)||"[]");
    if(!Array.isArray(saved))return [];
    const seen=new Set<string>();
    return saved.filter((visit):visit is RecentCourseVisit=>{
      if(!visit||visit.platform!=="xuexitong"||typeof visit.course_id!=="string"||
        !visit.course_id||!Number.isFinite(visit.at))return false;
      const key=visit.platform+":"+visit.course_id;
      if(seen.has(key))return false;
      seen.add(key);
      return true;
    }).slice(0,20);
  }catch{return [];}
}

function readActivity():ActivityEntry[]{
  try{
    const value=JSON.parse(window.localStorage.getItem(ACTIVITY_KEY)||"[]");
    return storedActivity(value);
  }catch{return [];}
}

/** Drop duplicate course titles so the picker reads as one row per course. */
function uniqueCourseOptions(courses:{course_id:string;title:string}[],selectedId:string){
  const seen=new Map<string,{id:string;title:string}>();
  for(const course of courses){
    const title=(course.title||"").trim();
    const key=title.replace(/\s+/g," ");
    if(!key)continue;
    if(!seen.has(key)||course.course_id===selectedId)seen.set(key,{id:course.course_id,title});
  }
  return [...seen.values()];
}

export default function App({onStartupReady}: {onStartupReady?:()=>void}={}){
  const [page,setPage]=useState<Page>("home");
  const [globalSettingsOpen,setGlobalSettingsOpen]=useState(false);
  const [globalSettingsTab,setGlobalSettingsTab]=useState<GlobalSettingsTab>("general");
  function openGlobalSettings(tab:GlobalSettingsTab="general"){
    setGlobalSettingsTab(tab);
    setGlobalSettingsOpen(true);
  }
  const {dark,mode,setMode,skin,setSkin,wallpaper,wallpaperStored,setWallpaper,accent,setAccent,toggleTheme,toggleSkin}=useAppearance();
  const [compactCards,setCompactCards]=useState(()=>{
    try{return window.localStorage.getItem("studyflow.cards.compact")==="true";}
    catch{return false;}
  });
  useEffect(()=>{
    try{window.localStorage.setItem("studyflow.cards.compact",String(compactCards));}
    catch{/* Preference remains available for this session. */}
  },[compactCards]);
  const [recentCourses,setRecentCourses]=useState<RecentCourseVisit[]>(readRecentCourses);
  useEffect(()=>{
    try{window.localStorage.setItem(RECENT_COURSES_KEY,JSON.stringify(recentCourses));}
    catch{/* Recent visits remain available for this session. */}
  },[recentCourses]);
  const [courseCatalogOpen,setCourseCatalogOpen]=useState(()=>{
    try{
      const saved=window.localStorage.getItem("studyflow.course.catalog-open");
      if(saved!==null)return saved==="true";
    }catch{/* Fall back to the viewport default. */}
    return typeof window==="undefined"||window.innerWidth>=1080;
  });
  useEffect(()=>{
    try{window.localStorage.setItem("studyflow.course.catalog-open",String(courseCatalogOpen));}
    catch{/* Preference remains available for this session. */}
  },[courseCatalogOpen]);
  const [xuexitongRunner,setXuexitongRunner]=useState<"heartbeat"|"browser">(()=>{
    try{return window.localStorage.getItem("studyflow.xuexitong.runner")==="browser"?"browser":"heartbeat";}
    catch{return "heartbeat";}
  });
  useEffect(()=>{
    try{window.localStorage.setItem("studyflow.xuexitong.runner",xuexitongRunner);}
    catch{/* Preference remains available for this session. */}
  },[xuexitongRunner]);
  useEffect(()=>{
    if(!courseCatalogOpen)return;
    const onKeyDown=(event:KeyboardEvent)=>{
      if(event.key==="Escape")setCourseCatalogOpen(false);
    };
    window.addEventListener("keydown",onKeyDown);
    return ()=>window.removeEventListener("keydown",onKeyDown);
  },[courseCatalogOpen]);

  const [platforms,setPlatforms]=useState<Record<Platform,PlatformState>>(initialPlatforms);
  const platformsRef=useRef(platforms);
  platformsRef.current=platforms;
  const syncCheckpoints=useRef({xuexitong:newCourseSyncCheckpoint()});
  const [syncFeedback,setSyncFeedback]=useState<Record<Platform,CourseSyncFeedback>>({
    xuexitong:{phase:"idle",error:"",lastSuccessAt:null,lastAttemptAt:null,stale:true}
  });
  const [statusCheckRevision,setStatusCheckRevision]=useState(0);
  const lastStatusCheckAt=useRef(0);
  const statusRequestRevision=useRef(0);
  const [busy,setBusy]=useState("");
  const [selectedCourse,setSelectedCourse]=useState<Course|null>(null);
  const [notice,setNotice]=useState("");
  const [clearLogsOpen,setClearLogsOpen]=useState(false);
  const [courseQueries,setCourseQueries]=useState<Record<Platform,string>>({xuexitong:""});
  const [activity,setActivity]=useState<ActivityEntry[]>(readActivity);
  const [recordFilter,setRecordFilter]=useState<ActivityFilter>({platform:"all",result:"all",query:""});
  const [logFilter,setLogFilter]=useState<ActivityFilter>({platform:"all",result:"all",query:""});
  const [platformSettingsOpen,setPlatformSettingsOpen]=useState<Platform|null>(null);
  const [settingsDraft,setSettingsDraft]=useState({dirty:false,saving:false});
  const pendingSettingsNavigation=useRef<(()=>void)|null>(null);
  const [discardSettingsOpen,setDiscardSettingsOpen]=useState(false);
  const [platformSettingsSection,setPlatformSettingsSection]=useState<PlatformSettingsSection>("parameters");
  const [platformLoginExpanded,setPlatformLoginExpanded]=useState<Record<Platform,boolean>>(readPlatformLoginExpanded);
  useEffect(()=>{
    try{window.localStorage.setItem(PLATFORM_LOGIN_EXPANDED_KEY,JSON.stringify(platformLoginExpanded));}
    catch{/* Local visual preference only. */}
  },[platformLoginExpanded]);
  const initialized=useRef(false);
  const desktop=isWindowsDesktop();
  const [consentAccepted,setConsentAccepted]=useState(!desktop);
  const releaseChangelog=useReleaseChangelog(desktop,consentAccepted);
  const {account,replace:replaceAccount}=useAccountProfile(desktop&&consentAccepted);
  const [accountOpen,setAccountOpen]=useState(false);

  const recordEvent=useCallback((platform:string,action:string,result:EventResult,detail:string,context:EventContext={})=>{
    const item:ActivityEntry={
      id:Date.now().toString(36)+"-"+Math.random().toString(36).slice(2,7),
      at:new Date().toISOString(),platform,action,result,detail,...cleanContext(context)
    };
    setActivity(previous=>{
      const next=[item,...previous].slice(0,100);
      try{window.localStorage.setItem(ACTIVITY_KEY,JSON.stringify(next));}
      catch{/* Activity history is best-effort and contains no credentials. */}
      return next;
    });
  },[]);

  // 无论当前停在哪一页，任务从运行变为完成时都发一次 Windows 系统通知。
  const notifiedRuns=useRef<Set<string>>(new Set());
  useEffect(()=>{
    if(!desktop||!consentAccepted)return;
    let live=true;
    let previous:{runId:string|null;state:string}|null=null;
    const poll=async()=>{
      try{
        const status=await xuexitongAutomationStatus();
        if(!live)return;
        const current={runId:status.run_id,state:status.state};
        const wasActive=Boolean(previous&&previous.runId===current.runId
          &&["running","paused","stopping"].includes(previous.state));
        previous=current;
        if(!wasActive||current.state!=="done")return;
        const runId=current.runId??"";
        if(!runId||notifiedRuns.current.has(runId))return;
        notifiedRuns.current.add(runId);
        const stats=status.stats;
        const body=(status.course_title||"学习通")+"：已完成 "+stats.tasks_done
          +" 个任务点 · "+stats.chapters_done+" 个章节";
        const shown=await notifyTaskFinished("prismxxt · 任务完成",body);
        recordEvent("学习通","任务完成",shown?"success":"info",body,{runId});
      }catch{/* 状态轮询失败不打扰用户。 */}
    };
    const timer=window.setInterval(()=>void poll(),4000);
    return()=>{live=false;window.clearInterval(timer);};
  },[desktop,consentAccepted,recordEvent]);

  const courses=useMemo(()=>Object.values(platforms).flatMap(item=>item.courses),[platforms]);
  useEffect(()=>{
    if(!selectedCourse)return;
    if(!selectedSessionCourse(courses,selectedCourse))setSelectedCourse(null);
  },[courses,selectedCourse]);
  const verifiedCourses=useMemo(()=>courses.filter(course=>
    !course.stale&&courseMetric(course).percent!==null
  ),[courses]);
  const learningCount=verifiedCourses.filter(course=>
    course.progress_percent!==null&&course.progress_percent>0&&course.progress_percent<100).length;
  const completedCount=verifiedCourses.filter(course=>
    course.progress_percent!==null&&course.progress_percent>=100).length;

  const refresh=useCallback(async()=>{
    if(!desktop)return;
    const requestRevision=++statusRequestRevision.current;
    lastStatusCheckAt.current=Date.now();
    setBusy("status");setNotice("");
    try{
      const statuses=await fetchStatuses();
      if(requestRevision!==statusRequestRevision.current)return;
      // A signed-out platform must invalidate older asynchronous course responses.
      for(const status of statuses){
        if(platformInfo(status.platform)&&status.status!=="connected"){
          invalidateCourseSync(syncCheckpoints.current[status.platform]);
        }
      }
      setSyncFeedback(previous=>{
        const next={...previous};
        for(const status of statuses){
          if(platformInfo(status.platform)&&status.status!=="connected"){
            next[status.platform]={...next[status.platform],phase:"idle",error:"",stale:true};
          }
        }
        return next;
      });
      setPlatforms(previous=>{
        const next={...previous};
        for(const status of statuses){
          if(!platformInfo(status.platform))continue;
          next[status.platform]={...status,courses:status.status==="connected"&&previous[status.platform].status==="connected"?previous[status.platform].courses:[]};
        }
        return next;
      });
      setStatusCheckRevision(previous=>previous+1);
      recordEvent("系统","检测平台连接","success","已读取平台真实登录状态");
    }catch(error){
      if(requestRevision!==statusRequestRevision.current)return;
      const message=friendlyBridgeError(error);
      setNotice(message);recordEvent("系统","检测平台连接","warning",message);
    }finally{
      if(requestRevision===statusRequestRevision.current)setBusy("");
    }
  },[desktop,recordEvent]);

  useEffect(()=>{
    if(!consentAccepted||initialized.current)return;
    initialized.current=true;
    void refresh();
  },[refresh,consentAccepted]);

  const sync=useCallback(async(platform:Platform,manual=false)=>{
    if(!desktop||!consentAccepted||!platformInfo(platform))return;
    if(platformsRef.current[platform].status!=="connected")return;
    const checkpoint=syncCheckpoints.current[platform];
    if(!shouldStartCourseSync(checkpoint,Date.now(),manual))return;
    const name=platformNames[platform]??platform;
    const epoch=checkpoint.epoch;
    checkpoint.inFlight=true;
    checkpoint.lastAttempt=Date.now();
    setSyncFeedback(previous=>({...previous,[platform]:{...previous[platform],phase:"syncing",error:"",lastAttemptAt:Date.now()}}));
    if(manual){setBusy(platform);setNotice("");}
    try{
      const list=await (manual?fetchCoursesFromDesktop(platform,true):fetchCoursesFromDesktop(platform));
      if(checkpoint.epoch!==epoch||platformsRef.current[platform].status!=="connected")return;
      checkpoint.lastSuccess=Date.now();
      setPlatforms(previous=>({...previous,[platform]:{...previous[platform],courses:list}}));
      setSyncFeedback(previous=>({...previous,[platform]:{...previous[platform],phase:"synced",error:"",lastSuccessAt:Date.now(),stale:false}}));
      if(manual)setNotice(name+"已同步 "+list.length+" 门真实课程");
      recordEvent(name,manual?"同步课程":"自动同步课程","success","读取到 "+list.length+" 门真实课程");
    }catch(error){
      if(checkpoint.epoch!==epoch)return;
      const message=friendlyBridgeError(error);
      setSyncFeedback(previous=>({...previous,[platform]:{...previous[platform],phase:"failed",error:message,stale:true}}));
      if(manual)setNotice(message);
      recordEvent(name,manual?"同步课程":"自动同步课程","warning",message);
    }finally{
      if(checkpoint.epoch===epoch)checkpoint.inFlight=false;
      // Even a superseded manual request must release its own button lock.
      if(manual)setBusy(previous=>previous===platform?"":previous);
    }
  },[desktop,consentAccepted,recordEvent]);

  // Startup/status recheck: load the connected platform. Entering or focusing
  // the platform page only refreshes stale data; the gate prevents duplicates.
  const lastObservedStatusCheck=useRef(0);
  useEffect(()=>{
    if(!desktop||!consentAccepted)return;
    const newStatusCheck=statusCheckRevision!==lastObservedStatusCheck.current;
    lastObservedStatusCheck.current=statusCheckRevision;
    for(const platform of ["xuexitong"] as const){
      if(platforms[platform].status!=="connected")continue;
      if(newStatusCheck||page==="platform-"+platform)void sync(platform);
    }
  },[desktop,consentAccepted,page,platforms.xuexitong.status,statusCheckRevision,sync]);

  // Keep the course list and server progress reasonably fresh while the
  // learning page remains open. The sync gate still prevents duplicate calls
  // and keeps its normal freshness/retry limits.
  useEffect(()=>{
    if(!desktop||!consentAccepted||page!=="platform-xuexitong"||platforms.xuexitong.status!=="connected")return;
    const timer=window.setInterval(()=>void sync("xuexitong"),30000);
    return()=>window.clearInterval(timer);
  },[desktop,consentAccepted,page,platforms.xuexitong.status,sync]);

  // Laptop sleep/overnight use may preserve an old UI "connected" flag.
  // Recheck the real session on wake before relying on cached course progress.
  useEffect(()=>{
    if(!desktop||!consentAccepted||typeof window.addEventListener!=="function")return;
    const onWake=()=>{
      if(Date.now()-lastStatusCheckAt.current>=5*60*1000)void refresh();
    };
    window.addEventListener("focus",onWake);
    return ()=>window.removeEventListener("focus",onWake);
  },[desktop,consentAccepted,refresh]);

  useEffect(()=>{
    if(!desktop||!consentAccepted||typeof window.addEventListener!=="function")return;
    const onFocus=()=>{
      const platform=page==="platform-xuexitong"?"xuexitong":null;
      if(platform&&platformsRef.current[platform].status==="connected")void sync(platform);
    };
    window.addEventListener("focus",onFocus);
    return ()=>window.removeEventListener("focus",onFocus);
  },[desktop,consentAccepted,page,sync]);

  function openPlatformSettings(platform:Platform,section:PlatformSettingsSection="parameters"){
    setPlatformSettingsSection(section);
    setPlatformSettingsOpen(platform);
  }
  function enterCourses(platform:Platform){
    setPlatformSettingsOpen(null);
    setSelectedCourse(null);
    setPage(("platform-"+platform) as Page);
  }
  function goPlatform(platform:Platform,openLogin=false){
    enterCourses(platform);
    if(openLogin){
      setPlatformLoginExpanded(previous=>({...previous,[platform]:true}));
      openPlatformSettings(platform,"account");
    }
  }
  function inspectCourse(course:Course){
    setRecentCourses(previous=>[
      {platform:course.platform,course_id:course.course_id,at:Date.now()},
      ...previous.filter(visit=>!(visit.platform===course.platform&&visit.course_id===course.course_id)),
    ].slice(0,20));
    setPlatformSettingsOpen(null);setSelectedCourse(course);
    setPage(("platform-"+course.platform) as Page);
  }
  function guardSettingsNavigation(action:()=>void){
    if(settingsDraft.saving)return;
    if(settingsDraft.dirty){pendingSettingsNavigation.current=action;setDiscardSettingsOpen(true);return;}
    action();
  }
  function closePlatformSettings(){guardSettingsNavigation(()=>setPlatformSettingsOpen(null));}
  function resolveSettingsDiscard(discard:boolean){
    const action=pendingSettingsNavigation.current;
    pendingSettingsNavigation.current=null;
    setDiscardSettingsOpen(false);
    if(discard&&action){setSettingsDraft({dirty:false,saving:false});action();}
  }

  const invalidatePlatform=useCallback((platform:Platform,resetStatus=false)=>{
    invalidateCourseSync(syncCheckpoints.current[platform]);
    setSyncFeedback(previous=>({...previous,[platform]:{...previous[platform],phase:"idle",error:"",stale:true}}));
    setPlatforms(previous=>({...previous,[platform]:resetStatus
      ?initialPlatforms[platform]
      :{...previous[platform],courses:[]}}));
    setSelectedCourse(previous=>previous?.platform===platform?null:previous);
  },[]);

  const closeAccount=useCallback(()=>setAccountOpen(false),[]);
  const onAccountChanged=useCallback((next:XuexitongSessionAccount|null)=>{
    replaceAccount(next);
    invalidatePlatform("xuexitong",true);
    void refresh();
  },[replaceAccount,invalidatePlatform,refresh]);
  function renderPlatformLogin(platform:Platform){
    if(platform!=="xuexitong")return null;
    return <XuexitongLoginPanel desktop={desktop} onConnected={()=>onAccountChanged(null)}/>;
  }

  const renderSettingsNavigation=()=>
    <nav className="sf-settings-menu" aria-label="平台设置分类">
      {([["account","账号与连接"],["parameters","平台默认参数"],["advanced","高级管理"]] as const).map(([section,label])=>
        <button type="button" key={section} aria-pressed={platformSettingsSection===section}
          disabled={settingsDraft.saving} onClick={()=>{if(section!==platformSettingsSection)guardSettingsNavigation(()=>{setPlatformSettingsSection(section);});}}>{label}</button>)}
    </nav>;
  const renderPlatformSettings=(platform:Platform)=> <section className="sf-platform-settings-view" aria-label={platformNames[platform]+"参数设置"}>
    {platformSettingsSection==="account"&&<PlatformCard definition={platformInfo(platform)!} state={platforms[platform]}
      desktop={desktop} busy={Boolean(busy)||syncFeedback[platform].phase==="syncing"} variant="account"
      expanded={platformLoginExpanded[platform]} onSync={()=>void sync(platform,true)}
      onEnterCourses={()=>enterCourses(platform)}
      onToggleLogin={()=>setPlatformLoginExpanded(previous=>({...previous,[platform]:!previous[platform]}))}>
      {renderPlatformLogin(platform)}
    </PlatformCard>}
    {platformSettingsSection!=="account"&&<>
      {platformSettingsSection==="parameters"&&<XuexitongSettingsPanel desktop={desktop} onDraftChange={setSettingsDraft}/>}
      {platformSettingsSection==="advanced"&&<p className="sf-muted">已保存的登录会话使用 Windows 凭据管理器；可在「账号与连接」清除。</p>}
    </>}
  </section>;

  // Platform configuration is a second-level overlay; the live course stays mounted.
  const renderPlatformDetail=(platform:Platform)=>{
    if(!platformInfo(platform))return null;
    const selected=activeSelectedCourse?.platform===platform?activeSelectedCourse:null;
    return <div className="sf-platform-workspace">
      {!selected&&<div className="sf-platform-toolbar actions" role="group" aria-label="平台操作">
        <button type="button" className="secondary"
          disabled={!desktop||Boolean(busy)||syncFeedback[platform].phase==="syncing"||platforms[platform].status!=="connected"}
          onClick={()=>void sync(platform,true)}>{syncFeedback[platform].phase==="syncing"?"课程同步中…":"同步课程列表"}</button>
      </div>}
      {selected?renderCourseWorkspace(selected):renderCourses(platform)}
      <SettingsDialog open={platformSettingsOpen===platform} dark={dark}
        navigation={renderSettingsNavigation()} contentKey={platformSettingsSection}
        title={platformNames[platform]+" · 设置"} onClose={closePlatformSettings}
        footer={<div className="actions">
          <button className="secondary" type="button"
            disabled={settingsDraft.saving} onClick={()=>guardSettingsNavigation(()=>{setPlatformSettingsOpen(null);setPage("logs");})}>日志与诊断</button>
          <button className="secondary" type="button"
            disabled={settingsDraft.saving} onClick={closePlatformSettings}>关闭</button>
        </div>}>
        {platformSettingsOpen===platform&&renderPlatformSettings(platform)}
      </SettingsDialog>
    </div>;
  };

  const renderMetrics=()=> <section className="sf-metrics-grid" aria-label="学习统计">
    <article className="sf-metric-card">
      <span className="sf-metric-icon"><BookOpen size={21}/></span>
      <div><small>全部课程</small><strong>{courses.length}<em>门</em></strong></div>
    </article>
    <article className="sf-metric-card">
      <span className="sf-metric-icon play"><ListChecks size={21}/></span>
      <div><small>部分内容已完成</small><strong>{learningCount}<em>门</em></strong>
</div>
    </article>
    <article className="sf-metric-card">
      <span className="sf-metric-icon done"><CheckCircle2 size={21}/></span>
      <div><small>内容全部完成</small><strong>{completedCount}<em>门</em></strong>
</div>
    </article>
    <article className="sf-metric-card"><span className="sf-metric-icon progress"><CircleGauge size={21}/></span><div><small>待核验课程</small><strong>{courses.length-verifiedCourses.length}<em>门</em></strong></div></article>
  </section>;

  const recentCourseList=recentCourses
    .map(visit=>courses.find(course=>course.platform===visit.platform&&course.course_id===visit.course_id))
    .filter((course):course is Course=>Boolean(course))
    .slice(0,4);
  const renderRecentCourses=()=> <section className="sf-recent-section">
    <div className="section-head">
      <h3>最近浏览</h3>
      <button className="text-button" type="button" onClick={()=>goPlatform("xuexitong")}>
        查看课程<ChevronRight size={16}/>
      </button>
    </div>
    {courses.length===0
      ?<EmptyState icon={BookOpen} title="暂无已同步课程"
          description="先完成平台登录，连接验证通过后会自动同步真实课程。"
          action={<button className="secondary" type="button" onClick={()=>goPlatform("xuexitong",true)}>管理平台登录</button>}/>
      :recentCourseList.length===0
        ?<EmptyState icon={BookOpen} title="暂无最近浏览的课程"
          description="打开任意课程后，会在这里保留最近浏览记录。"
          action={<button className="secondary" type="button" onClick={()=>goPlatform("xuexitong")}>浏览课程</button>}/>
      :<div className="sf-recent-list">
        {recentCourseList.map(course=>{
          const data=presentCourse(course);
          return <article className="sf-recent-row" key={course.platform+":"+course.course_id}>
            <CourseThumb course={course}/>
            <div className="sf-recent-main">
              <div className="sf-recent-title-line">
                <span className="sf-course-platform-tag xuexitong">{platformNames[course.platform]}</span>
                <strong title={course.title}>{course.title}</strong>
                {data.percent===100&&<span className="sf-completed-tag">内容全部完成</span>}
              </div>
              <div className="sf-recent-progress-label">
                <span>{data.percent===null?"暂无平台核验记录":courseMetric(course).label+"："+data.percent.toFixed(1)+"%"}</span>
                {course.stale&&<span>数据可能已过期</span>}
              </div>
              {data.percent!==null&&<div className="sf-recent-track" role="progressbar"
                aria-label="服务器已核验进度" aria-valuemin={0} aria-valuemax={100}
                aria-valuenow={data.percent}><span style={{width:data.percent+"%"}}/></div>}
            </div>
            <button className="secondary sf-recent-detail" type="button"
              onClick={()=>inspectCourse(course)}>
              课程详情
            </button>
          </article>;
        })}
      </div>}
  </section>;

  const renderCourseWorkspace=(course:Course)=>{
    const scope="course:"+course.platform+":"+course.course_id+":";
    return <section className={"sf-course-workspace"+(courseCatalogOpen?" sf-catalog-open":"")}
      aria-label={course.title+" · 课程工作台"}>
      <div className="sf-course-detail-topline">
        <div className="sf-course-context">
          <button className="secondary sf-course-back" type="button" onClick={()=>enterCourses(course.platform)}><ArrowLeft size={15}/>课程列表</button>
          <h2 title={course.title}>{course.title}</h2>
        </div>
        <div className="sf-course-top-actions">
          <button className="secondary sf-course-catalog-action" type="button"
            aria-expanded={courseCatalogOpen} aria-controls={scope+"chapters"}
            title={courseCatalogOpen?"隐藏章节与任务点":"显示章节与任务点"}
            onClick={()=>setCourseCatalogOpen(value=>!value)}>
            <ListTree size={15}/>{courseCatalogOpen?"隐藏章节":"章节"}
          </button>
        </div>
      </div>
      <div className="sf-course-body">
        <div className="sf-course-main">
          <section className="sf-course-playback-stage" aria-label="任务模块状态">
            <div className="sf-course-player-heading">
              <h3>刷课控制</h3>
            </div>
            <div className="sf-course-mode-bar">
              <strong>刷课方式</strong>
              <div className="sf-zd-mode-options" role="group" aria-label="学习通刷课方式">
                <button type="button" className={xuexitongRunner==="heartbeat"?"active":""}
                  aria-pressed={xuexitongRunner==="heartbeat"}
                  onClick={()=>setXuexitongRunner("heartbeat")}>本地心跳（无浏览器）</button>
                <button type="button" className={xuexitongRunner==="browser"?"active":""}
                  aria-pressed={xuexitongRunner==="browser"}
                  onClick={()=>setXuexitongRunner("browser")}>浏览器自动化</button>
              </div>
            </div>
            {xuexitongRunner==="heartbeat"
              ?<div className="sf-course-run-panel" id={scope+"run-heartbeat"} aria-label="本地心跳刷课">
                <XuexitongHeartbeatPanel key={"xuexitong-heartbeat:"+course.course_id} course={course} desktop={desktop}/>
              </div>
              :<div className="sf-course-run-panel" id={scope+"run-browser"} aria-label="浏览器自动化">
                <XuexitongAutomationPanel course={course} desktop={desktop} compact
                  onEvent={(action,result,detail,context)=>recordEvent("学习通",action,result,detail,context)}/>
              </div>}
          </section>
        </div>
        {courseCatalogOpen&&<button type="button" className="sf-course-catalog-backdrop"
          aria-label="关闭章节与任务点" onClick={()=>setCourseCatalogOpen(false)}/>}
        <aside className="sf-course-catalog" id={scope+"chapters"} title="课程章节与资源"
          aria-label="课程章节与资源" hidden={!courseCatalogOpen}>
          <div className="sf-course-catalog-head">
            <span className="sf-course-catalog-label"><ListTree size={14} aria-hidden="true"/>章节</span>
            <button type="button" className="sf-course-catalog-close" title="隐藏章节与任务点"
              aria-label="隐藏章节与任务点" onClick={()=>setCourseCatalogOpen(false)}><X size={15}/></button>
          </div>
          <div className="sf-course-catalog-body">
            <XuexitongCourseDetailPanel key={"xuexitong-catalog:"+course.course_id} course={course} desktop={desktop}/>
          </div>
        </aside>
      </div>
    </section>;
  };

  const activeSelectedCourse=selectedSessionCourse(courses,selectedCourse);
  const workspaceCourse=(page==="platform-xuexitong"&&activeSelectedCourse?.platform==="xuexitong")
    ?activeSelectedCourse:null;
  const headerPlatform:Platform|null=page==="platform-xuexitong"?"xuexitong":null;
  const activeMetric=workspaceCourse?courseMetric(workspaceCourse):null;
  const activeCourseProgress=activeMetric?.percent??null;
  const platformOverview=headerPlatform?platformProgressOverview(platforms[headerPlatform].courses):null;

  const renderCourses=(platform:Platform)=>{
    const platformCourses=platforms[platform].courses;
    const query=courseQueries[platform];
    const search=query.trim().toLocaleLowerCase();
    const visible=platformCourses.filter(course=>
      course.title.toLocaleLowerCase().includes(search)||
      course.course_id.toLocaleLowerCase().includes(search));
    const feedback=syncFeedback[platform];
    const lastSuccess=feedback.lastSuccessAt?new Date(feedback.lastSuccessAt).toLocaleTimeString():"暂无成功同步";
    const syncStatus=feedback.phase==="syncing"?"正在自动读取真实课程…":
      feedback.phase==="failed"?"自动同步失败 · "+feedback.error:
      feedback.stale?"同步结果可能已过期 · 上次成功 "+lastSuccess:
      "自动同步正常 · 上次成功 "+lastSuccess;
    return <section className="sf-platform-courses" aria-label={platformNames[platform]+"课程列表"}>
      <div className="section-head"><h3>课程列表</h3>
        <span className="sf-muted" role="status" aria-live="polite">{syncStatus}</span>
      </div>
      <div className="sf-search-toolbar">
        <label className="sf-search"><Search size={16}/><input type="search"
          placeholder="搜索当前平台课程名称或 ID" value={query} onChange={event=>{const value=event.target.value;setCourseQueries(previous=>({...previous,[platform]:value}));}}
          aria-label="搜索当前平台课程"/></label>
      </div>
      {visible.length>0
        ?<div className="course-grid">{visible.map(course=>
          <CourseCard course={course} onInspect={inspectCourse} key={course.platform+":"+course.course_id}/>)}</div>
        :<EmptyState icon={BookOpen}
          title={platformCourses.length>0?"未找到匹配课程":"暂无真实课程数据"}
          description={platformCourses.length>0
            ?"可以更换搜索词。当前只显示"+platformNames[platform]+"课程。"
            :platforms[platform].status==="connected"
              ?syncFeedback[platform].phase==="syncing"?"正在自动读取课程，请稍候。"
              :syncFeedback[platform].phase==="failed"
                ?"读取失败："+syncFeedback[platform].error+"；请点击「同步课程列表」重试。"
                :"已自动尝试读取当前平台课程；如课程尚未出现，可点击「同步课程列表」重试。"
              :"请点击下方「前往账号登录」登录当前平台，登录通过后会自动同步真实课程。"}
          action={platforms[platform].status!=="connected"
            ?<button className="secondary" type="button"
              onClick={()=>{
                setPlatformLoginExpanded(previous=>({...previous,[platform]:true}));
                openPlatformSettings(platform,"account");
              }}>
                前往账号登录
              </button>:undefined}/>}
    </section>;
  };

  const recordedEvents=executionEvents(activity);
  const visibleRecords=filterActivity(recordedEvents,recordFilter);
  const visibleLogs=filterActivity(activity,logFilter);
  const renderRecords=()=> <section className="sf-section">
    <div className="section-head"><h3>执行与核验记录</h3></div>
    <p className="sf-muted">本机最近记录，进程结束不代表平台确认完成。</p>
    <ActivityFilterBar events={recordedEvents} filter={recordFilter} onChange={setRecordFilter} visibleCount={visibleRecords.length}/>
    {recordedEvents.length===0?<EmptyState icon={History} title="暂无执行或核验记录" description="实际启动、停止和核验后会在这里留下记录。"/>:visibleRecords.length===0?<EmptyState icon={Search} title="没有符合筛选条件的记录" description="请调整平台、结果或搜索条件。"/>:<div className="sf-history-list">{visibleRecords.map(event=>{
      const course=event.courseId?courses.find(course=>platformNames[course.platform]===event.platform&&course.course_id===event.courseId&&!course.stale):undefined;
      return <article key={event.id}><time dateTime={event.at}>{new Date(event.at).toLocaleString()}</time><div><strong>{event.action}</strong><span>{activityResultLabels[event.result]} · {event.platform}{course?" · "+course.title:event.courseId?" · 历史课程":" · 平台记录"}</span><p>{event.detail}</p></div>{course&&<button className="secondary" onClick={()=>inspectCourse(course)}>查看课程</button>}</article>;
    })}</div>}
  </section>;

  const renderLogs=()=> <section>
    <div className="section-head"><h3>本机操作记录</h3>
      <button className="secondary" type="button" disabled={activity.length===0}
        onClick={()=>setClearLogsOpen(true)}>
        清空记录
      </button>
    </div>
    <ActivityFilterBar events={activity} filter={logFilter} onChange={setLogFilter} visibleCount={visibleLogs.length}/>
    {activity.length===0
      ?<EmptyState icon={Activity} title="暂无操作记录" description="平台连接检测、课程同步和任务操作会显示在这里。"/>
      :visibleLogs.length===0?<EmptyState icon={Search} title="没有符合筛选条件的记录" description="请调整平台、结果或搜索条件。"/>
      :<div className="sf-log-list">{visibleLogs.map(item=>{const course=item.courseId?courses.find(course=>platformNames[course.platform]===item.platform&&course.course_id===item.courseId&&!course.stale):undefined;return <article className="sf-log-row" key={item.id}>
        <span className={"sf-log-indicator "+item.result} aria-hidden="true"/>
        <div className="sf-log-main"><div><strong>{item.action}</strong><span>{activityResultLabels[item.result]} · {item.platform}{course?" · "+course.title:""}</span></div>
          <p>{item.detail}</p></div>
        <time dateTime={item.at}>{new Date(item.at).toLocaleString()}</time>
        {course&&<button type="button" className="secondary sf-log-course" onClick={()=>inspectCourse(course)}>查看课程</button>}
      </article>})}</div>}
  </section>;

  return <>
    <AppShell page={page} settingsOpen={globalSettingsOpen} onOpenSettings={()=>openGlobalSettings()} onNavigate={next=>{
      if(next==="platform-xuexitong"){goPlatform("xuexitong");return;}
      setPlatformSettingsOpen(null);
      setSelectedCourse(null);
      setPage(next);
    }}
      dark={dark} onThemeToggle={toggleTheme} onRefresh={()=>void refresh()} refreshBusy={Boolean(busy)} refreshing={busy==="status"}
      skin={skin} onSkinToggle={toggleSkin}
      desktop={desktop} notice={notice} onDismissNotice={()=>setNotice("")}
      account={account} onOpenAccount={()=>setAccountOpen(true)}
      compact={compactCards}
      headerTitle={workspaceCourse?"课程详情":undefined}
      currentPlatform={headerPlatform?platformNames[headerPlatform]:undefined}
      currentCourseTitle={workspaceCourse?.title} courseProgress={activeCourseProgress} platformOverview={platformOverview}
      metricLabel={activeMetric?.label}
      currentPlatformStatus={headerPlatform?platforms[headerPlatform].status:undefined}
      selectedCourseId={workspaceCourse?.course_id??""}
      courseOptions={headerPlatform?uniqueCourseOptions(platforms[headerPlatform].courses.filter(course=>!course.stale),workspaceCourse?.course_id??""):[]}
      onCourseSelect={id=>{
        if(!id){setSelectedCourse(null);return;}
        const course=courses.find(course=>course.platform===headerPlatform&&course.course_id===id&&!course.stale);
        if(course)inspectCourse(course);
      }}>
      {page==="home"&&<>{renderMetrics()}{renderRecentCourses()}</>}
      {page==="platform-xuexitong"&&renderPlatformDetail("xuexitong")}
      {page==="records"&&renderRecords()}
      {page==="logs"&&renderLogs()}
    </AppShell>
    <AccountDialog open={accountOpen} dark={dark} desktop={desktop&&consentAccepted}
      account={account} onClose={closeAccount}
      onChanged={onAccountChanged}
      onEnterCourses={()=>{setAccountOpen(false);enterCourses("xuexitong");}}/>
    <GlobalSettingsModal open={globalSettingsOpen} dark={dark}
      activeTab={globalSettingsTab} onTabChange={setGlobalSettingsTab} onClose={()=>setGlobalSettingsOpen(false)}>
      {globalSettingsTab==="ai"&&<XuexitongAiSettingsPanel desktop={desktop&&consentAccepted}
        onEvent={(action,result,detail,context)=>recordEvent("AI 答题",action,result,detail,context)}/>}
      {globalSettingsTab==="cache"&&<CacheSettingsPanel desktop={desktop&&consentAccepted} dark={dark}/>}
      {globalSettingsTab==="general"&&<section className="settings-card">
        <h3>外观</h3>
        <p className="sf-muted">外观偏好即时生效，无需另行保存。</p>
        <div className="sf-settings-line">
          <div><strong>界面主题</strong></div>
          <ThemeModeSelector mode={mode} onChange={setMode}/>
        </div>
        <div className="sf-skin-settings">
          <div>
            <strong>界面风格</strong>
            <p>第一套为石墨绿意紧凑工作台；第二套为液态玻璃浮层，可随时切回。</p>
          </div>
          <SkinModeSelector skin={skin} onChange={setSkin}/>
        </div>
        <div className="sf-skin-settings">
          <div>
            <strong>主题色</strong>
            <p>同步影响高光、图标、按钮与进度条；深色和浅色主题会自动调整文字对比度。</p>
          </div>
          <ThemeAccentPicker value={accent} onChange={setAccent}/>
        </div>
        <div className="sf-skin-settings">
          <div>
            <strong>背景壁纸</strong>
            <p>上传自己的图片会压缩后保存在本机；选择图片后自动切到液态玻璃界面。</p>
          </div>
          <WallpaperPicker value={wallpaper} stored={wallpaperStored}
            onChange={setWallpaper} onUseGlass={()=>setSkin("liquid-glass")}/>
        </div>
        <div className="sf-settings-line">
          <div><strong>紧凑卡片</strong></div>
          <Switch checked={compactCards} aria-label="紧凑卡片" onChange={setCompactCards}/>
        </div>
      </section>}
      <UpdatePanel desktop={desktop&&consentAccepted}
        visible={globalSettingsOpen&&globalSettingsTab==="updates"} embedded
        onDownloaded={setNotice} onOpenChangelog={releaseChangelog.openHistory}/>
      {globalSettingsTab==="about"&&<AboutOpenSourcePanel desktop={desktop}/>}
    </GlobalSettingsModal>
    <PrismxxtConsentGate desktop={desktop} dark={dark} onAccepted={()=>setConsentAccepted(true)} onResolved={onStartupReady}/>
    <ReleaseNotesDialog state={releaseChangelog.dialog} dark={dark} onClose={releaseChangelog.close}
      onRetry={releaseChangelog.retry}
      onOpenUpdates={()=>{releaseChangelog.close();openGlobalSettings("updates");}}/>
    <ConfirmDialog open={discardSettingsOpen} dark={dark} danger
      title="放弃尚未保存的修改？"
      description="当前设置表单中的修改还没有保存。离开后将恢复为最近一次已确认的设置。"
      confirmLabel="放弃修改" cancelLabel="继续编辑"
      onConfirm={()=>resolveSettingsDiscard(true)} onCancel={()=>resolveSettingsDiscard(false)}/>
    <ConfirmDialog open={clearLogsOpen} dark={dark} danger
      title="清空本机操作记录？"
      description="将删除prismxxt 保存在本机的操作与核验记录。"
      warning="不会删除平台课程、官方学习记录或账号凭据。清空后无法恢复这些本机记录。"
      confirmLabel="清空记录" cancelLabel="取消"
      onConfirm={()=>{setActivity([]);try{window.localStorage.removeItem(ACTIVITY_KEY);}catch{};setClearLogsOpen(false);}}
      onCancel={()=>setClearLogsOpen(false)}/>
  </>;
}
