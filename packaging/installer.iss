; TypeCount 安装程序（Inno Setup 6）
; 目标：单文件 Setup，默认装到当前用户目录，全程不需要管理员权限。
; 不联网、不加自更新、不写安装目录里的统计数据。

#define MyAppName "TypeCount"
#define MyAppVersion "1.5.1"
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
; 装了两门语言，但不要弹语言选择框：按系统语言自动挑，和程序里 language=auto 一致
ShowLanguageDialog=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

; 界面上的自定义文案，两种语言各一份，用 {cm:Key} 引用
[CustomMessages]
chinesesimplified.TaskGroup=附加任务：
chinesesimplified.TaskDesktopIcon=创建桌面快捷方式
chinesesimplified.TaskAutostart=开机时自动启动（只在托盘里统计，不弹窗口）
chinesesimplified.UninstallIcon=卸载 TypeCount
chinesesimplified.RunApp=立即启动 TypeCount
english.TaskGroup=Additional tasks:
english.TaskDesktopIcon=Create a desktop shortcut
english.TaskAutostart=Start automatically at sign-in (counts in the tray, no window)
english.UninstallIcon=Uninstall TypeCount
english.RunApp=Launch TypeCount now

[Tasks]
Name: "desktopicon"; Description: "{cm:TaskDesktopIcon}"; GroupDescription: "{cm:TaskGroup}"; Flags: unchecked
Name: "autostart"; Description: "{cm:TaskAutostart}"; GroupDescription: "{cm:TaskGroup}"; Flags: unchecked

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
Name: "{group}\{cm:UninstallIcon}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\TypeCount"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\TypeCount"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\TypeCount_Start.vbs"""; WorkingDir: "{app}"; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; 先让后台守护自己退出，避免卸载时文件被占用
Filename: "{app}\{#MyAppExeName}"; Parameters: "--stop"; Flags: runhidden waituntilterminated; RunOnceId: "TypeCountStopDaemon"

[Code]
var
  RemoveUserData: Boolean;

{ 安装界面上的人话走这里：英文装英文提示，其余按中文。
  不用 [CustomMessages] 是因为这几段是多行文本，放 Pascal 里更好控。 }
function Txt(const Zh, En: String): String;
begin
  if ActiveLanguage = 'english' then
    Result := En
  else
    Result := Zh;
end;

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
    Txt('TypeCount 正在运行。' + #13#10 + #13#10 +
        '安装或升级需要先关掉它，否则程序文件会被占用。' + #13#10 + #13#10 +
        '点「是」：现在自动关闭并继续安装（统计数据不受影响）' + #13#10 +
        '点「否」：退出安装，稍后自己关掉再装',
        'TypeCount is running.' + #13#10 + #13#10 +
        'Setup needs to close it first, otherwise the program files are locked.' + #13#10 + #13#10 +
        'Yes: close it now and continue (your stats are not affected)' + #13#10 +
        'No: quit Setup and close TypeCount yourself, then run Setup again'),
    mbConfirmation, MB_YESNO);
  if Answer <> IDYES then
  begin
    Result := False;
    Exit;
  end;

  StopTypeCount();
  Result := WaitTypeCountExit(15);
  if not Result then
    MsgBox(Txt('TypeCount 没能自动关闭。' + #13#10 + #13#10 +
             '请右键任务栏托盘里的 TypeCount 图标，选择「退出」，然后重新运行安装程序。',
             'TypeCount could not be closed automatically.' + #13#10 + #13#10 +
             'Right-click the TypeCount icon in the notification area, choose Quit, then run Setup again.'),
      mbError, MB_OK);
end;

{ ---------------- 卸载删数据 ----------------
  /DATADIR=<path> 只是自动化测试用的钩子，正常卸载不会传它。规则（任一条不满足就
  「什么都不删」并记日志，绝不回退去删默认数据目录）：

    1. 只在静默卸载时生效；
    2. 先做可靠规范化（CanonicalizePath）：只接受 "X:\..." 本机绝对路径，UNC、
       \\?\ 设备路径、相对路径一律拒绝；'/' 归一成 '\'；折叠重复分隔符；'.' 段丢弃；
       '..' 段直接拒绝；每一段用父目录枚举对齐成真实长名，所以大小写不同、8.3 短名
       写法都会先解析到同一个真实路径再比较，不靠原始字符串前缀判断；
    3. 必须严格位于 %TEMP% 之内且不是 %TEMP% 本身（用规范化后的路径逐段比）；
    4. 最后一级目录名必须是 tc_ 前缀（测试专用）；
    5. 祖先链检查从卷根开始一级一级查到目标本身，包含卷根、%TEMP% 自身及其所有上级，
       不是只看 %TEMP% 以下的子路径；
    6. 目标目录内部（限深度和条目数）不允许出现重解析点，枚举不了也按「不安全」处理；
    7. 正常卸载（不传 /DATADIR）检查的是数据目录自己那条真实路径链，起点是该路径的
       卷根，不会拿 %TEMP% 去和它对；
    8. 所有「无法确认」的情况一律拒绝删除。 }

var
  ScanBudget: Integer;

{ 只认 "X:\..."：盘符 + 冒号 + 反斜杠 }
function IsDriveAbs(const P: String): Boolean;
var
  C: Char;
begin
  Result := False;
  if Length(P) < 3 then Exit;
  if P[2] <> ':' then Exit;
  if P[3] <> '\' then Exit;
  C := P[1];
  Result := ((C >= 'A') and (C <= 'Z')) or ((C >= 'a') and (C <= 'z'));
end;

{ 把原始输入规范化成一条可比较的真实路径。
  成功返回 True；出现 UNC / 设备路径 / 相对路径 / '..' 段就返回 False（上层一律拒绝）。 }
function CanonicalizePath(const InPath: String; var OutPath: String): Boolean;
var
  S, Drive, Rest, Comp, Cur: String;
  I, J: Integer;
  FR: TFindRec;
  Found: Boolean;
begin
  Result := False;
  OutPath := '';
  S := Trim(InPath);
  if S = '' then Exit;
  for I := 1 to Length(S) do
    if S[I] = '/' then
      S[I] := '\';
  { UNC（\\server\share）和 \\?\ 设备路径：无法用 FindFirst 逐级校验祖先，直接拒绝 }
  if Copy(S, 1, 2) = '\\' then Exit;
  if not IsDriveAbs(S) then Exit;

  Drive := Uppercase(Copy(S, 1, 1)) + ':\';
  Rest := Copy(S, 4, Length(S));
  Cur := Drive;
  I := 1;
  while I <= Length(Rest) + 1 do
  begin
    J := I;
    while (J <= Length(Rest)) and (Rest[J] <> '\') do
      J := J + 1;
    Comp := Copy(Rest, I, J - I);
    I := J + 1;
    if Comp = '..' then
    begin
      { 不做事后消解：消解后语义仍可能被联接改写，直接拒绝 }
      OutPath := '';
      Exit;
    end;
    if (Comp <> '') and (Comp <> '.') then
    begin
      { 用父目录枚举把这一段换成真实长名：大小写、8.3 短名别名都对齐到同一个目录 }
      Found := False;
      if FindFirst(Cur + '*', FR) then
      begin
        try
          repeat
            if (CompareText(FR.Name, Comp) = 0) or
               ((FR.AlternateName <> '') and (CompareText(FR.AlternateName, Comp) = 0)) then
            begin
              Comp := FR.Name;
              Found := True;
            end;
          until Found or (not FindNext(FR));
        finally
          FindClose(FR);
        end;
      end;
      Cur := Cur + Comp + '\';
    end;
  end;

  { 去掉末尾分隔符，卷根除外 }
  if Length(Cur) > 3 then
    Cur := Copy(Cur, 1, Length(Cur) - 1);
  OutPath := Cur;
  Result := True;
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

{ 从卷根开始逐级检查整条链，任何一级（含卷根、含目标本身）是重解析点就返回 True。
  「路径里有哪一级不存在」也算无法确认，返回 True（上层据此拒绝删除）。 }
function ChainHasReparse(const Canon: String): Boolean;
var
  I, L: Integer;
  Prefix: String;
begin
  Result := True;
  if not IsDriveAbs(Canon) then Exit;

  Prefix := Copy(Canon, 1, 3);
  if not DirExists(Prefix) then Exit;
  if IsReparsePoint(Prefix) then Exit;

  Result := False;
  L := Length(Canon);
  I := 4;
  while I <= L do
  begin
    if Canon[I] = '\' then
    begin
      Prefix := Copy(Canon, 1, I - 1);
      if not DirExists(Prefix) then
      begin
        Result := True;
        Exit;
      end;
      if IsReparsePoint(Prefix) then
      begin
        Result := True;
        Exit;
      end;
    end;
    I := I + 1;
  end;

  if not DirExists(Canon) then
  begin
    Result := True;
    Exit;
  end;
  if IsReparsePoint(Canon) then
    Result := True;
end;

{ 递归扫目标目录内部有没有重解析点。返回 True = 不安全（含枚举失败、超预算、到底没扫完）。
  两条「没检查到就当有风险」的规则：
    - 目录打不开 / FindFirst 失败 → 不安全；
    - 深度用到底（Depth = 1）却还遇到子目录 → 不安全，因为再往下就看不见了，
      里面有没有目录联接无从确认，宁可整棵拒绝删除。 }
function ScanTree(const Dir: String; Depth: Integer): Boolean;
var
  FR: TFindRec;
  Child: String;
  Bad: Boolean;
begin
  Result := True;
  if Depth <= 0 then Exit;
  if not FindFirst(Dir + '\*', FR) then Exit;

  Bad := False;
  try
    repeat
      ScanBudget := ScanBudget - 1;
      if ScanBudget < 0 then
      begin
        Bad := True;
      end
      else if (FR.Name <> '.') and (FR.Name <> '..') then
      begin
        if (FR.Attributes and $400) <> 0 then
          Bad := True
        else if (FR.Attributes and $10) <> 0 then
        begin
          if Depth <= 1 then
          begin
            { 还能看到一层目录，但已经没有剩余深度去扫它内部：判不安全 }
            Bad := True;
          end
          else
          begin
            Child := Dir + '\' + FR.Name;
            if ScanTree(Child, Depth - 1) then
              Bad := True;
          end;
        end;
      end;
    until Bad or (not FindNext(FR));
  finally
    FindClose(FR);
  end;
  Result := Bad;
end;

{ 纯粹的安全判定：输入候选路径与 %TEMP%，返回可删的规范化路径；拒绝时返回 '' 并给出原因 }
function ValidateDataDirCandidate(const Cand, TempRootRaw: String; var Reason: String): String;
var
  P, T, Leaf: String;
  I: Integer;
begin
  Result := '';
  Reason := '';

  if not CanonicalizePath(Cand, P) then
  begin
    Reason := '路径不是可安全判定的本机绝对路径（UNC/设备路径/相对路径/含 .. 段）';
    Exit;
  end;
  if not CanonicalizePath(TempRootRaw, T) then
  begin
    Reason := '%TEMP% 自身无法规范化，边界无法确认';
    Exit;
  end;

  if Length(P) <= Length(T) + 1 then
  begin
    Reason := '路径太短或就是 %TEMP% 本身';
    Exit;
  end;
  if CompareText(Copy(P, 1, Length(T)), T) <> 0 then
  begin
    Reason := '不在 %TEMP% 之内';
    Exit;
  end;
  if P[Length(T) + 1] <> '\' then
  begin
    Reason := '不在 %TEMP% 之内（分隔符不符）';
    Exit;
  end;

  Leaf := '';
  I := Length(P);
  while (I > 1) and (P[I] <> '\') do
  begin
    Leaf := P[I] + Leaf;
    I := I - 1;
  end;
  if Copy(Lowercase(Leaf), 1, 3) <> 'tc_' then
  begin
    Reason := '目录名不是 tc_ 前缀（测试专用）：' + Leaf;
    Exit;
  end;

  if ChainHasReparse(P) then
  begin
    Reason := '路径链上存在目录联接/符号链接或无法确认（含卷根、%TEMP% 及其上级）：' + P;
    Exit;
  end;

  ScanBudget := 4000;
  if ScanTree(P, 8) then
  begin
    Reason := '目标目录内部存在目录联接/符号链接，或无法枚举，拒绝删除：' + P;
    Exit;
  end;

  Result := P;
end;

function ResolveDeleteTarget(): String;
var
  P, Reason: String;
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

  Result := ValidateDataDirCandidate(P, ExpandConstant('{%TEMP}'), Reason);
  if Result = '' then
    Log('拒绝 /DATADIR：' + Reason)
  else
    Log('/DATADIR 通过校验：' + Result);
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
    Txt('是否同时删除 TypeCount 的统计数据？' + #13#10 + #13#10 +
        '统计数据位置：' + #13#10 + ExpectedDataDir() + #13#10 + #13#10 +
        '选择「是」删除统计数据；选择「否」保留（默认保留，以后重装还能接着用）。',
        'Also delete TypeCount''s stats?' + #13#10 + #13#10 +
        'Stats folder:' + #13#10 + ExpectedDataDir() + #13#10 + #13#10 +
        'Yes deletes the stats; No keeps them (the default, so a later reinstall can pick up where you left off).'),
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2);
  RemoveUserData := (Answer = IDYES);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir, Reason, TempRoot: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if RemoveUserData then
    begin
      DataDir := ResolveDeleteTarget();
      if DataDir = '' then
      begin
        { 给了不接受的 /DATADIR：什么都不删，绝不改删默认目录 }
        Log('拒绝删除数据：目标不可接受（见上一条日志）');
        Exit;
      end;

      { 校验和删除之间有时间差，删之前按同一条规则再跑一遍：
        链上（含卷根与 %TEMP%）不能有重解析点，目录内部也不能有。
        正常卸载走的是数据目录自己的路径链，起点是该路径的卷根。 }
      TempRoot := ExpandConstant('{%TEMP}');
      if Trim(ExpandConstant('{param:DATADIR|}')) = '' then
      begin
        { 正常卸载：数据目录 = ExpectedDataDir()，只用链检查，不套 %TEMP% 边界 }
        if ChainHasReparse(DataDir) then
        begin
          Log('拒绝删除数据：数据目录路径链上存在目录联接/符号链接或无法确认，已放弃：' + DataDir);
          Exit;
        end;
        ScanBudget := 4000;
        if ScanTree(DataDir, 8) then
        begin
          Log('拒绝删除数据：数据目录内部存在目录联接/符号链接或无法枚举，已放弃：' + DataDir);
          Exit;
        end;
      end
      else
      begin
        if ValidateDataDirCandidate(DataDir, TempRoot, Reason) = '' then
        begin
          Log('拒绝删除数据：删除前复查未通过（' + Reason + '），已放弃：' + DataDir);
          Exit;
        end;
      end;

      if DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;
