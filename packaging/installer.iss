; TypeCount 安装程序（Inno Setup 6）
; 目标：单文件 Setup，默认装到当前用户目录，全程不需要管理员权限。
; 不联网、不加自更新、不写安装目录里的统计数据。

#define MyAppName "TypeCount"
#define MyAppVersion "1.4.5"
#define MyAppPublisher "TaoByteDev"
#define MyAppExeName "TypeCount.exe"

[Setup]
; AppId 一旦发布就不要改，否则升级会变成两套
AppId={{6D2B1F2E-6E0B-4F5B-9E4C-3F5C7E1A9B21}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\TypeCount
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=TypeCount_Setup
SetupIconFile=..\assets\typecount.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AllowNoIcons=yes
CloseApplications=yes
RestartApplications=no
; 不改系统级设置，不申请提权
ChangesAssociations=no
ChangesEnvironment=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked
Name: "autostart"; Description: "开机时自动启动（只在托盘里统计，不弹窗口）"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; onedir 产物整目录装进去；不含源码、测试、工具、文档
Source: "..\dist\TypeCount\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 开机自启用的隐藏启动器
Source: "launcher\TypeCount_Start.vbs"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; 升级时先清掉旧的运行库目录，避免新旧版本 DLL 混在一起
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\TypeCount"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\卸载 TypeCount"; Filename: "{uninstallexe}"
Name: "{autodesktop}\TypeCount"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\TypeCount"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\TypeCount_Start.vbs"""; WorkingDir: "{app}"; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 TypeCount"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; 先让后台守护自己退出，避免卸载时文件被占用
Filename: "{app}\{#MyAppExeName}"; Parameters: "--stop"; Flags: runhidden waituntilterminated; RunOnceId: "TypeCountStopDaemon"

[Code]
var
  RemoveUserData: Boolean;

function ExpectedDataDir(): String;
begin
  Result := AddBackslash(ExpandConstant('{localappdata}')) + 'TypeCount';
end;

function InitializeUninstall(): Boolean;
var
  Answer: Integer;
  Param: String;
begin
  Result := True;
  RemoveUserData := False;

  Param := Lowercase(Trim(ExpandConstant('{param:DELETEDATA|0}')));
  if UninstallSilent then
  begin
    { 静默卸载默认保留数据；要删必须显式给 /DELETEDATA=1 }
    if (Param = '1') or (Param = 'yes') or (Param = 'true') then
      RemoveUserData := True;
    Exit;
  end;

  Answer := MsgBox(
    '是否同时删除 TypeCount 的统计数据？' + #13#10 + #13#10 +
    '统计数据位置：' + #13#10 + ExpectedDataDir() + #13#10 + #13#10 +
    '选择「是」删除统计数据；选择「否」保留（默认保留，以后重装还能接着用）。',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
  RemoveUserData := (Answer = IDYES);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if RemoveUserData then
    begin
      DataDir := ExpectedDataDir();
      { 只删这个确切路径，别的一律不碰 }
      if (DataDir <> '') and (CompareText(DataDir, ExpectedDataDir()) = 0) and DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;