; prismxxt Windows installer (Inno Setup 7)
; Builds from the Tauri release output in src-tauri\target\release.
; Compile: "D:\Program Files\Inno Setup 7\ISCC.exe" packaging\inno\studyflow.iss

#define AppName "prismxxt"
#define AppVersion "1.0.0-rc001"
#define AppVerNumeric "1.0.0.1"
#define AppPublisher "Elisoar"
#define AppExeName "studyflow.exe"
#define RepoRoot "..\.."
#define ReleaseDir RepoRoot + "\src-tauri\target\release"

[Setup]
AppId={{6F1D9C2A-4B37-4C0E-9A21-7D3F5B8E2C14}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/Elisoar111/prismxxt
AppSupportURL=https://github.com/Elisoar111/prismxxt
AppUpdatesURL=https://github.com/Elisoar111/prismxxt/releases
AppComments=统一学习助手 · prismxxt
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#ReleaseDir}\bundle\inno
OutputBaseFilename=prismxxt-{#AppVersion}-x64-setup
SetupIconFile={#RepoRoot}\src-tauri\icons\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVerNumeric}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVerNumeric}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} 安装程序

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#ReleaseDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ReleaseDir}\bin\studyflow-bridge\*"; DestDir: "{app}\bin\studyflow-bridge"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ReleaseDir}\legacy\zhidao\*"; DestDir: "{app}\legacy\zhidao"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#ReleaseDir}\legal\*"; DestDir: "{app}\legal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\src-tauri\icons\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\icon.ico"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\icon.ico"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\legacy"
Type: filesandordirs; Name: "{app}\legal"

[Code]
const
  WebView2ClientKey = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WebView2RuntimeAvailable: Boolean;
var
  Version: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\' + WebView2ClientKey, 'pv', Version) or
    RegQueryStringValue(HKLM, 'SOFTWARE\' + WebView2ClientKey, 'pv', Version) or
    RegQueryStringValue(HKCU, 'Software\' + WebView2ClientKey, 'pv', Version);
end;

function InitializeSetup: Boolean;
begin
  Result := True;
  if not WebView2RuntimeAvailable then
    if MsgBox('未检测到 Microsoft Edge WebView2 运行时。' + #13#10 +
      'prismxxt 界面依赖该组件，请先从微软官网安装后重新启动prismxxt：' + #13#10 +
      'https://go.microsoft.com/fwlink/p/?LinkId=2124703' + #13#10#13#10 +
      '仍要继续安装吗？', mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
end;

function BridgePath: String;
begin
  Result := ExpandConstant('{app}\bin\studyflow-bridge\studyflow-bridge.exe');
end;

function WaitForBridgeUnlocked: Boolean;
var
  Stream: TFileStream;
begin
  Result := True;
  if not FileExists(BridgePath) then
    Exit;
  while True do
  begin
    try
      Stream := TFileStream.Create(BridgePath, fmOpenWrite or fmShareExclusive);
      Stream.Free;
      Exit;
    except
      if MsgBox('prismxxt 后台程序 studyflow-bridge.exe 仍在运行或文件不可写。' + #13#10 +
        '请先停止学习任务并退出prismxxt，再点击“重试”。' + #13#10 +
        '若prismxxt 已退出，请在任务管理器中结束残留的 studyflow-bridge.exe。' + #13#10 +
        '安装器不会跳过该文件。', mbError, MB_RETRYCANCEL) <> IDRETRY then
      begin
        Result := False;
        Exit;
      end;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not WaitForBridgeUnlocked then
    Result := 'prismxxt 后台程序仍在运行，安装已取消。';
end;

function InitializeUninstall: Boolean;
begin
  Result := WaitForBridgeUnlocked;
end;
