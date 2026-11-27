; Inno Setup Script for Telegram Media Uploader (tgupsend)
; Builds a Windows setup wizard installing the standalone application with desktop/start-menu shortcuts and uninstaller.

#define MyAppName "Telegram Media Uploader"
#define MyAppExeName "tgupsend.exe"
#ifndef BinaryDir
  #define BinaryDir AddBackslash(SourcePath) + "..\dist"
#endif
#define BinaryPath AddBackslash(BinaryDir) + MyAppExeName
#define MyAppVersion GetStringFileInfo(BinaryPath, "ProductVersion")
#if MyAppVersion == ""
  #error The tgupsend executable has no ProductVersion. Build it with tgupsend.spec first.
#endif
#define ProfileDir "{localappdata}\tgupsend"
#define MyAppPublisher "arthuralvesdev"
#define MyAppURL "https://github.com/arthuralvesdev/tgupsend"

[Setup]
AppId={{9F82B3A4-12C5-49C3-89F1-A87A26F7D234}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\tgupsend
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=..\dist
OutputBaseFilename=tgupsend-setup-v{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startmenuicon"; Description: "Create Start Menu shortcut"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{#ProfileDir}"; Flags: uninsneveruninstall

[Files]
Source: "{#BinaryPath}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\config.example.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\assets\icon.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\icon.png"; DestDir: "{app}\assets"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: """{#ProfileDir}\config.json"""; Tasks: startmenuicon; IconFilename: "{app}\assets\icon.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: """{#ProfileDir}\config.json"""; Tasks: desktopicon; IconFilename: "{app}\assets\icon.ico"

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: """{#ProfileDir}\config.json"""; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent unchecked
