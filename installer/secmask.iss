; ============================================================
;  SecMask インストーラー定義（Inno Setup 6）
;  作成: build\build_windows.bat（Inno Setup がある場合に自動実行）
;        または  "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" /DAppVersion=1.6.1 installer\secmask.iss
;  方針:
;   - 管理者権限は不要（ユーザーごとのインストール。%LOCALAPPDATA%\Programs\SecMask 1.6）
;   - 画面は日本語。スタートメニュー・デスクトップ・「送る」メニューにショートカット
;   - インターネット接続は不要。インストーラー自身は通信しない
;     （アプリは、利用者が設定で許可し、送信確認画面で許可した場合のみ Amazon Bedrock と通信する）
;   - アンインストール時、設定（%APPDATA%\SecMask-1.6）は既定で残す（確認して削除可能）
;   - v1.6.x は v1.5.x・v1.4.x・v1.3.x と別の AppId・インストール先・設定フォルダを使い、並べてインストールできる
;     （旧版のインストール・設定・履歴は変更しない）
; ============================================================
#ifndef AppVersion
  #define AppVersion "1.6.1"
#endif
#define AppName "SecMask 1.6"
#define AppJaName "SecMask 機密情報マスキングツール 1.6"

[Setup]
; v1.3.x（{6C1F3B0E-...}）・v1.4.x（{B7E2A4C9-...}）・v1.5.x（{4E8D2B71-...}）とは別の AppId（旧版に影響しないようにする）
AppId={{CAD60A1F-3C75-4FEB-A96C-BF2ADFBB98EA}
AppName={#AppJaName}
AppVersion={#AppVersion}
AppVerName={#AppJaName} {#AppVersion}
AppPublisher=SecMask Project
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; Windows 10 / 11（64bit）
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=SecMask-Setup-{#AppVersion}
SetupIconFile=..\assets\secmask.ico
UninstallDisplayIcon={app}\SecMask.exe
UninstallDisplayName={#AppJaName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSES.md
InfoBeforeFile=installer_info.txt
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにアイコンを作る"; GroupDescription: "アイコン:"
Name: "sendto"; Description: "右クリックの「送る」メニューに追加する（ファイルを選んで SecMask で開けます）"; GroupDescription: "アイコン:"

[Files]
Source: "..\dist\SecMask\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\SecMask.exe"; Comment: "機密情報を見つけて伏せ字にします"
Name: "{autoprograms}\{#AppName} 操作マニュアル"; Filename: "{app}\docs\操作マニュアル.html"; Check: FileExists(ExpandConstant('{app}\docs\操作マニュアル.html'))
Name: "{autoprograms}\{#AppName} ライセンス情報"; Filename: "{app}\licenses\INDEX.txt"; Check: FileExists(ExpandConstant('{app}\licenses\INDEX.txt'))
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\SecMask.exe"; Tasks: desktopicon
Name: "{usersendto}\{#AppName}（機密情報マスキング）"; Filename: "{app}\SecMask.exe"; Tasks: sendto

[Run]
Filename: "{app}\SecMask.exe"; Description: "SecMask を起動する"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Cfg: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Cfg := ExpandConstant('{userappdata}\SecMask-1.6');  // v1.6 専用の設定・履歴（旧版の設定は削除しない）
    if DirExists(Cfg) then
      // サイレントアンインストール（/SUPPRESSMSGBOXES）時は確認せず「いいえ」（設定を残す）とする
      if SuppressibleMsgBox('SecMask の設定（ルール・辞書・プロファイル・ログ）も削除しますか？' + #13#10 +
                '「いいえ」を選ぶと、再インストール時に設定を引き継げます。',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(Cfg, True, True, True);
  end;
end;
