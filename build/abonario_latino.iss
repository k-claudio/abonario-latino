; Instalador do Abonario Latino (Inno Setup 6 ou 7), compilado pelo build\make_installer.py.
; O make_installer.py passa /DMyAppName (com acento), /DMyAppVersion, /DSourceDir e /DOutputDir.
; Este arquivo fica so com ASCII: sem BOM, o Inno Setup poderia ler os acentos errado.
#ifndef MyAppName
  #define MyAppName "Abonario Latino"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\AbonarioLatino"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

[Setup]
; AppId proprio (o Abonario em portugues tem outro): os dois convivem
AppId={{42244A29-6E88-49B2-B2B3-17EF434BC006}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0.0
DefaultDirName={localappdata}\Programs\AbonarioLatino
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=AbonarioLatino-{#MyAppVersion}-instalador
SetupIconFile=..\app\ui\abonario.ico
UninstallDisplayIcon={app}\AbonarioLatino.exe
UninstallDisplayName={#MyAppName}
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=no
CloseApplications=yes

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; numa atualizacao, as bibliotecas da versao anterior saem antes da copia
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\AbonarioLatino.exe"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\AbonarioLatino.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\AbonarioLatino.exe"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
