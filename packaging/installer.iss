; TypeCount 安装程序（Inno Setup 6）
; 目标：单文件 Setup，默认装到当前用户目录，全程不需要管理员权限。
; 不联网、不加自更新、不写安装目录里的统计数据。

#define MyAppName "TypeCount"
#define MyAppVersion "1.4.6"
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
; 升级时程序若还在跑，由 [Code] 的 InitializeSetup 负责关掉/中止，不靠重启程序
RestartApplications=no
; 产品只承诺 Windows 10/11 64 位；MinVersion 挡住 Win7/8.1，避免装上去跑不起来
MinVersion=10.0
; 需要安装日志，方便出问题时排查（日志里不含用户统计内容）
SetupLogging=yes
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

{ ---------------- 单实例检测 ----------------
  为什么不用 AppMutex= 指令：typecount.py 的互斥量名是按数据目录算出来的
  （Local\TypeCount_<stable_tag(DATA_DIR.lower())>，stable_tag 是 32 位 FNV-1a，
  输入按 UTF-8 编码），数据目录里带用户名，每个 Windows 用户都不一样。
  AppMutex 是编译期写死的常量，对不上。这里用同样的算法在 [Code] 里算同一个名字，
  再调 CheckForMutexes，效果等价。
  注意：Pascal 这侧必须和 Python 一样按 UTF-8 取字节，所以下面按码点自己拆字节；
  直接拿 AnsiString 会在中文用户名下算错（Windows ANSI 代码页 ≠ UTF-8）。 }
procedure FnvStep(var H: LongWord; B: Byte);
begin
  H := (H xor LongWord(B)) * 16777619;
end;

{ Inno 的 Pascal Script 没有 IntToHex，也不支持函数内 const，自己拼 8 位小写十六进制 }
function Hex8(const V: LongWord): String;
var
  I: Integer;
  N: LongWord;
  Digits: String;
begin
  Digits := '0123456789abcdef';
  Result := '';
  N := V;
  for I := 1 to 8 do
  begin
    Result := Digits[(N and $F) + 1] + Result;
    N := N shr 4;
  end;
end;

function Fnv1a32Tag(const S: String): String;
var
  I, N: Integer;
  CP: Cardinal;
  T: String;
  H: LongWord;
begin
  T := Lowercase(S);
  H := 2166136261;
  I := 1;
  N := Length(T);
  while I <= N do
  begin
    CP := Ord(T[I]);
    { 代理对：拼成一个码点再编码 }
    if (CP >= $D800) and (CP <= $DBFF) and (I < N) then
    begin
      CP := $10000 + ((CP - $D800) shl 10) + (Ord(T[I + 1]) - $DC00);
      I := I + 1;
    end;
    if CP < $80 then
      FnvStep(H, Byte(CP))
    else if CP < $800 then
    begin
      FnvStep(H, Byte($C0 or (CP shr 6)));
      FnvStep(H, Byte($80 or (CP and $3F)));
    end
    else if CP < $10000 then
    begin
      FnvStep(H, Byte($E0 or (CP shr 12)));
      FnvStep(H, Byte($80 or ((CP shr 6) and $3F)));
      FnvStep(H, Byte($80 or (CP and $3F)));
    end
    else
    begin
      FnvStep(H, Byte($F0 or (CP shr 18)));
      FnvStep(H, Byte($80 or ((CP shr 12) and $3F)));
      FnvStep(H, Byte($80 or ((CP shr 6) and $3F)));
      FnvStep(H, Byte($80 or (CP and $3F)));
    end;
    I := I + 1;
  end;
  Result := Hex8(H);
end;

function AppMutexName(): String;
begin
  Result := 'Local\TypeCount_' + Fnv1a32Tag(ExpectedDataDir());
end;

function IsTypeCountRunning(): Boolean;
begin
  Result := CheckForMutexes(AppMutexName());
  if not Result then
    { 托盘窗口名固定是 TypeCount，兜住上面对非 ASCII 路径算不出同名互斥量的情况 }
    Result := (FindWindowByWindowName('TypeCount') <> 0);
end;

procedure StopTypeCount();
var
  Rc: Integer;
begin
  { --stop 是程序自带的"让后台守护退出"开关，和卸载时用的是同一个 }
  Exec(ExpandConstant('{app}\{#MyAppExeName}'), '--stop', '', SW_HIDE, ewWaitUntilTerminated, Rc);
end;

procedure PauseMs(Milliseconds: Integer);
var
  Rc: Integer;
begin
  { [Code] 里没有可靠的 Sleep，用系统自带的 PowerShell 做一次短暂等待。
    Windows 10/11 一定带 Windows PowerShell，不额外依赖别的东西。 }
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "Start-Sleep -Milliseconds ' +
    IntToStr(Milliseconds) + '"',
    '', SW_HIDE, ewWaitUntilTerminated, Rc);
end;

function WaitTypeCountExit(Tries: Integer): Boolean;
begin
  Result := not IsTypeCountRunning();
  while (not Result) and (Tries > 0) do
  begin
    PauseMs(300);
    Result := not IsTypeCountRunning();
    Tries := Tries - 1;
  end;
end;

function InitializeSetup(): Boolean;
var
  Answer: Integer;
begin
  Result := True;
  if not IsTypeCountRunning() then
    Exit;

  if WizardSilent then
  begin
    { 静默安装/升级：先尝试关掉，关不掉就中止，绝不硬覆盖正在运行的文件 }
    StopTypeCount();
    Result := WaitTypeCountExit(15);
    if Result then
      Log('静默安装：检测到运行中的 TypeCount，已用 --stop 关闭')
    else
      Log('静默安装：TypeCount 仍在运行，中止安装');
    Exit;
  end;

  Answer := MsgBox(
    'TypeCount 正在运行。' + #13#10 + #13#10 +
    '安装或升级需要先关掉它，否则程序文件会被占用。' + #13#10 + #13#10 +
    '点「是」：现在自动关闭并继续安装（统计数据不受影响）' + #13#10 +
    '点「否」：退出安装，稍后自己关掉再装',
    mbConfirmation, MB_YESNO);
  if Answer <> IDYES then
  begin
    Result := False;
    Exit;
  end;

  StopTypeCount();
  Result := WaitTypeCountExit(15);
  if not Result then
    MsgBox('TypeCount 没能自动关闭。' + #13#10 + #13#10 +
      '请右键任务栏托盘里的 TypeCount 图标，选择「退出」，然后重新运行安装程序。',
      mbError, MB_OK);
end;

{ ---------------- 卸载删数据 ----------------
  /DATADIR=<path> 只是为了自动化测试能在一个临时目录里验证"删除数据"分支而存在的
  测试钩子，正常卸载不会用到它。收紧后的规则（任一条不满足就「什么都不删」）：
    1. 只在静默卸载时生效；
    2. 路径做规范化（去首尾空格、/ 转 \、去尾部反斜杠）后必须是绝对路径；
    3. 必须严格位于 %TEMP% 之内，且不能是 %TEMP% 本身；
    4. 不允许出现 .. 段（归一化后的路径里也不许）；
    5. 最后一级目录名必须以 tc_ 开头（测试专用前缀，挡掉随便指向别的临时目录）；
    6. 从 %TEMP% 往下每一级（含目标本身）都不能是重解析点（目录联接/符号链接），
       否则 DelTree 会顺着联接删到外面去；
    7. 任何拒绝分支都只记日志，绝不回退去删默认数据目录。 }

function NormalizePath(const S: String): String;
var
  I: Integer;
  R: String;
begin
  R := Trim(S);
  for I := 1 to Length(R) do
  begin
    if R[I] = '/' then
      R[I] := '\';
  end;
  Result := R;
end;

{ [Code] 里没有 GetFileAttributes，用 FindFirst 读属性位：
  FILE_ATTRIBUTE_REPARSE_POINT = $400，目录联接和符号链接都会带这一位 }
function IsReparsePoint(const Path: String): Boolean;
var
  FR: TFindRec;
begin
  Result := False;
  if FindFirst(Path, FR) then
  begin
    try
      Result := (FR.Attributes and $400) <> 0;
    finally
      FindClose(FR);
    end;
  end;
end;

{ 有任一段是重解析点就返回 True }
function HasReparsePoint(const Root, Full: String): Boolean;
var
  I: Integer;
  Prefix: String;
begin
  Result := False;
  I := Length(Root) + 1;
  while I <= Length(Full) do
  begin
    if Full[I] = '\' then
    begin
      Prefix := Copy(Full, 1, I - 1);
      if IsReparsePoint(Prefix) then
      begin
        Result := True;
        Exit;
      end;
    end;
    I := I + 1;
  end;
  if IsReparsePoint(Full) then
    Result := True;
end;

function ResolveDeleteTarget(): String;
var
  P, T, Leaf: String;
  I: Integer;
begin
  Result := '';
  P := Trim(ExpandConstant('{param:DATADIR|}'));
  if P = '' then
  begin
    { 没给测试参数：保持原有行为，删的就是这个用户自己的数据目录 }
    Result := ExpectedDataDir();
    Exit;
  end;

  if not UninstallSilent then
  begin
    Log('忽略 /DATADIR：只在静默卸载时接受该测试参数');
    Exit;
  end;

  T := NormalizePath(ExpandConstant('{%TEMP}'));
  if T = '' then
    Exit;
  P := NormalizePath(P);
  T := RemoveBackslashUnlessRoot(T);
  P := RemoveBackslashUnlessRoot(P);

  { 绝对路径：盘符 + 冒号 }
  if (Length(P) < 3) or (P[2] <> ':') then
  begin
    Log('拒绝 /DATADIR：不是绝对路径');
    Exit;
  end;

  { .. 段：路径里出现 ".." 一律拒绝（含 "a\..\b" 和 "..\x"） }
  if Pos('..', P) > 0 then
  begin
    Log('拒绝 /DATADIR：包含 .. 路径段');
    Exit;
  end;

  if Length(P) <= Length(T) + 1 then
  begin
    Log('拒绝 /DATADIR：路径太短或就是 %TEMP% 本身');
    Exit;
  end;
  if CompareText(Copy(P, 1, Length(T)), T) <> 0 then
  begin
    Log('拒绝 /DATADIR：不在 %TEMP% 之内');
    Exit;
  end;
  if P[Length(T) + 1] <> '\' then
  begin
    Log('拒绝 /DATADIR：不在 %TEMP% 之内（分隔符不符）');
    Exit;
  end;

  { 最后一级目录名必须以 tc_ 开头 }
  Leaf := '';
  I := Length(P);
  while (I > 1) and (P[I] <> '\') do
  begin
    Leaf := P[I] + Leaf;
    I := I - 1;
  end;
  if Copy(Lowercase(Leaf), 1, 3) <> 'tc_' then
  begin
    Log('拒绝 /DATADIR：目录名不是 tc_ 前缀（测试专用）：' + Leaf);
    Exit;
  end;

  { 目录联接 / 符号链接：任何一级是重解析点都拒绝 }
  if HasReparsePoint(T, P) then
  begin
    Log('拒绝 /DATADIR：路径中存在目录联接或符号链接：' + P);
    Exit;
  end;

  Result := P;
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
      DataDir := ResolveDeleteTarget();
      if DataDir = '' then
      begin
        { 给了不接受的 /DATADIR：什么都不删，绝不改删默认目录 }
        Log('拒绝删除数据：/DATADIR 不可接受（见上一条日志）');
        Exit;
      end;
      { 删除前再查一次（检查与删除之间可能被换成联接） }
      if HasReparsePoint(RemoveBackslashUnlessRoot(NormalizePath(ExpandConstant('{%TEMP}'))), DataDir) then
      begin
        Log('拒绝删除数据：删除前复查发现重解析点，已放弃：' + DataDir);
        Exit;
      end;
      if (DataDir <> '') and (Pos(':', DataDir) > 0) and DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;