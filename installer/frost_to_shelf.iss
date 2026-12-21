; Inno Setup – a verziót a workflow adja át: ISCC /DAppVersion=1.2.3
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6B0C5E1A-3F5D-4C57-9E0B-5F2A7C1D8E34}
AppName=Frost to Shelf
AppVersion={#AppVersion}
AppPublisher=Fresh Corner
DefaultDirName={localappdata}\Programs\FrostToShelf
DefaultGroupName=Frost to Shelf
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=FrostToShelf-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\FrostToShelf.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "hungarian"; MessagesFile: "compiler:Languages\Hungarian.isl"

[Tasks]
Name: "desktopicon"; Description: "Asztali parancsikon"; Flags: unchecked

[Files]
Source: "..\dist\FrostToShelf\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Frost to Shelf"; Filename: "{app}\FrostToShelf.exe"
Name: "{autodesktop}\Frost to Shelf"; Filename: "{app}\FrostToShelf.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FrostToShelf.exe"; Description: "Frost to Shelf indítása"; Flags: nowait postinstall skipifsilent
