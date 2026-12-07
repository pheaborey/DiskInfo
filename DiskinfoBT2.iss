#define AppName "DiskinfoBT2"
#define AppVersion "1.0.0"

[Setup]
AppId={{BA58BB8F-74C7-4828-90FD-07451A64E177}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=BT2
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\DiskinfoBT2.exe
SetupIconFile=assets\DiskinfoBT2.ico
OutputDir=dist
OutputBaseFilename=DiskinfoBT2-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "dist\DiskinfoBT2\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\DiskinfoBT2"; Filename: "{app}\DiskinfoBT2.exe"
Name: "{autodesktop}\DiskinfoBT2"; Filename: "{app}\DiskinfoBT2.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DiskinfoBT2.exe"; Description: "Launch DiskinfoBT2"; Flags: postinstall nowait skipifsilent
