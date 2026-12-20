; The Windows installer of ShotSync (Inno Setup 6), made by .github/workflows/build.yml from the portable folder.
; It installs for the user only (no administrator): in %LOCALAPPDATA%\Programs\ShotSync, where the program can
; also put its optional CUDA component (addons\cuda). Start menu entry, optional desktop icon, uninstaller.
; Built with: ISCC -DAppVersion=2.0.0b1 -DNumVersion=2.0.0 -DSourceDir=<portable folder> -DOutDir=<folder> ShotSync.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumVersion
  #define NumVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\ShotSync"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif

[Setup]
AppId={{6F1B5B2E-4C8A-4E57-9D0B-5A3C2E7F9A41}
AppName=ShotSync
AppVersion={#AppVersion}
AppVerName=ShotSync {#AppVersion}
AppPublisher=BlueClapboard
AppPublisherURL=https://github.com/BlueClapboard/shotsync
AppSupportURL=https://github.com/BlueClapboard/shotsync/issues
VersionInfoVersion={#NumVersion}
DefaultDirName={autopf}\ShotSync
DefaultGroupName=ShotSync
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile={#SourceDir}\LICENSE
SetupIconFile={#SourceDir}\shotsync\ui\icon.ico
UninstallDisplayIcon={app}\shotsync\ui\icon.ico
OutputDir={#OutDir}
OutputBaseFilename=ShotSync-Windows-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; an update leaves nothing of the version before (the CUDA component, in addons, stays)
Type: filesandordirs; Name: "{app}\shotsync"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\tools"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ShotSync"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m shotsync.launcher"; WorkingDir: "{app}"; IconFilename: "{app}\shotsync\ui\icon.ico"
Name: "{autodesktop}\ShotSync"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m shotsync.launcher"; WorkingDir: "{app}"; IconFilename: "{app}\shotsync\ui\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m shotsync.launcher"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,ShotSync}"; Flags: nowait postinstall
; (also when ShotSync updates itself: it runs the new installer with /SILENT and closes)

[INI]
; the mark of the installed copy: ShotSync can update itself with the next installer (shotsync/updates.py)
Filename: "{app}\shotsync-install.ini"; Section: "install"; Key: "version"; String: "{#AppVersion}"; Flags: uninsdeletesection

[UninstallDelete]
; what the program writes in its folder: the CUDA component and the compiled Python files
Type: filesandordirs; Name: "{app}\addons"
Type: filesandordirs; Name: "{app}\shotsync"
Type: filesandordirs; Name: "{app}\python"
Type: files; Name: "{app}\shotsync-install.ini"
Type: dirifempty; Name: "{app}"
