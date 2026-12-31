; RADIMCOM setup (Inno Setup 6). Built by installer/make_installer.py, which passes:
;   /DAppVersion=0.115rc1 /DVersionNumeric=0.115.0.101 /DBuildDir=<staged program> /DOutDir=<dist> /DIconFile=<ico>
;   /DDsdVersion=<VERSION of install_dsd.py> /DPythonAbi=<X.Y of the bundled Python, for lib\whisper>
; One setup for a new installation and for an upgrade: an upgrade keeps the folder and data\ (settings, memories,
; logs, recordings). No administrator rights (installed per user); only the USB drivers ask for them.
; Upgrade = the chosen folder has data\config.json or RADIMCOM.exe: an installation by this setup, or an older zip
; installation (0.114 and older: .venv, start.bat), which it says on the first page, the folder page and the last one.
; An upgrade skips the SDR setup at the end and offers DSD-FME only when the installed one is of another version.

#ifndef AppVersion
  #error Build with installer/make_installer.py
#endif

[Setup]
AppId={{6E0A3C2B-5D1F-4B7A-9C1E-2A7F0D3B8E41}
AppName=RADIMCOM
AppVersion={#AppVersion}
AppVerName=RADIMCOM {#AppVersion}
AppPublisher=Radim Mutina
AppPublisherURL=https://github.com/om2amr/RADIMCOM
AppSupportURL=https://github.com/om2amr/RADIMCOM/issues
AppUpdatesURL=https://github.com/om2amr/RADIMCOM/releases
VersionInfoVersion={#VersionNumeric}
VersionInfoProductName=RADIMCOM
VersionInfoDescription=RADIMCOM setup
DefaultDirName={sd}\RADIMCOM
DefaultGroupName=RADIMCOM
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=RADIMCOM_Setup_v{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\RADIMCOM.exe
UninstallDisplayName=RADIMCOM
WizardStyle=modern
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
CloseApplications=force
RestartApplications=no
ShowLanguageDialog=auto
LicenseFile={#BuildDir}\LICENSE
UsePreviousTasks=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "sk"; MessagesFile: "compiler:Languages\Slovak.isl"
Name: "cs"; MessagesFile: "compiler:Languages\Czech.isl"

[CustomMessages]
en.Drivers=USB drivers (they ask for administrator rights):
en.Zadig=Run Zadig: WinUSB driver for RTL-SDR dongles and the Airspy (once for every dongle new to this PC)
en.ZadigNote=An RTL-SDR dongle (or Airspy) that was never installed on this PC needs the WinUSB driver: tick Zadig above. The setup explains what to do in it.
en.ZadigHelp=Zadig starts now (it asks for administrator rights). Every dongle that has never been installed on this PC needs the WinUSB driver once:%n%n1. Connect the dongle.%n2. Menu Options: tick List All Devices.%n3. In the list select "Bulk-In, Interface (Interface 0)" (sometimes "RTL2838UHIDIR"; Airspy: "AIRSPY").%n    Do NOT select your keyboard, mouse or other devices.%n4. On the right leave WinUSB and click Replace Driver (or Install Driver); wait for "successfully installed".%n5. Repeat for every other dongle, then close Zadig.%n%nA dongle that already works with WinUSB (e.g. in SDR#) can be skipped. More in DRIVERS.txt.
en.Whisper=Download the ATC speech to text (Whisper, about 1.7 GB: faster-whisper + the model fine-tuned on ATC)
en.WhisperUpdate=Install the ATC speech to text again for the new Python of RADIMCOM (faster-whisper, about 200 MB)
en.D3XX=Install the FTDI D3XX driver for the LimeSDR Mini
en.Extras=Optional:
en.Broker=Built-in MQTT broker (instead of a separate one such as Mosquitto)
en.Rpi=Files for a Raspberry Pi with remote dongles (install script, rtltcp-manager, its updates)
en.Dsd=Download the DSD-FME decoder (DSD mode, digital voice; shows a patent notice)
en.Tetra=TETRA decoder (EXPERIMENTAL; shows a legal notice, downloads the speech codec from ETSI)
en.TetraNotice=TETRA decoder (EXPERIMENTAL): please read%n%n- TETRA networks are private radio networks. "Not encrypted" does not mean "public": in many countries it is forbidden to listen to transmissions that are not meant for you, or to record, use or pass on what was heard. Find out what the law of your country allows and receive only what you are allowed to. The decision and the responsibility are yours.%n%n- RADIMCOM does not decrypt anything. Encrypted calls stay muted.%n%n- The speech codec is the property of ETSI and may be covered by patents; using it may require a licence in your country. It is not part of RADIMCOM: the setup downloads its source code from etsi.org and compiles it on this PC.%n%n- It is experimental, without any warranty.%n%nDo you accept this and want to install the TETRA decoder?
en.Autostart=Start RADIMCOM with Windows (in the tray)
en.SdrSetup=Configure the SDR dongles and start RADIMCOM (connect the dongles first)
en.Launch=Start RADIMCOM
en.DataFolder=RADIMCOM data folder
en.SdrSetupIcon=RADIMCOM SDR setup
en.ServerConsole=RADIMCOM in a console (troubleshooting)
en.DevCopy=This folder is a RADIMCOM development copy (git). Choose another folder.
en.Running=RADIMCOM is running. Close it (tray icon, right click, Exit RADIMCOM) and click Retry.
en.DelData=Also delete your RADIMCOM data (settings, memories, logs, recordings) in%n%1?
en.Upgrade=Upgrade: RADIMCOM in this folder is upgraded to {#AppVersion}. Your data (data\ folder: settings, memories, logs, recordings) stays.
en.UpgradeZip=Upgrade: an older RADIMCOM (0.114 or older, installed from a zip) is in this folder. It is upgraded to {#AppVersion} and becomes the RADIMCOM app (own window, tray icon, own Python). Your data (data\ folder: settings, memories, logs, recordings) stays.
en.NewInstall=A new installation (no RADIMCOM in this folder). If you have an older RADIMCOM, choose its folder to upgrade it.
en.Console=RADIMCOM is running from this folder in a console window (start.bat). Close that window and click Retry.
en.DsdUpdate=Update the DSD-FME decoder to the version this RADIMCOM needs (shows a patent notice)
sk.Drivers=USB ovládače (vyžiadajú si práva správcu):
sk.Zadig=Spustiť Zadig: ovládač WinUSB pre RTL-SDR dongly a Airspy (raz pre každý dongle, ktorý je na tomto PC nový)
sk.ZadigNote=RTL-SDR dongle (alebo Airspy), ktorý ešte nebol na tomto PC nainštalovaný, potrebuje ovládač WinUSB: zaškrtnite Zadig vyššie. Inštalátor vysvetlí, čo v ňom urobiť.
sk.ZadigHelp=Teraz sa spustí Zadig (vyžiada si práva správcu). Každý dongle, ktorý ešte nebol na tomto PC nainštalovaný, potrebuje raz ovládač WinUSB:%n%n1. Pripojte dongle.%n2. Menu Options: zaškrtnite List All Devices.%n3. V zozname vyberte „Bulk-In, Interface (Interface 0)“ (niekedy „RTL2838UHIDIR“; Airspy: „AIRSPY“).%n    NEVYBERAJTE klávesnicu, myš ani iné zariadenia.%n4. Vpravo nechajte WinUSB a kliknite na Replace Driver (alebo Install Driver); počkajte na „successfully installed“.%n5. Zopakujte pre každý ďalší dongle a Zadig zatvorte.%n%nDongle, ktorý už s WinUSB funguje (napr. v SDR#), môžete preskočiť. Viac v DRIVERS.txt.
sk.Whisper=Stiahnuť prepis hlasu ATC na text (Whisper, asi 1,7 GB: faster-whisper + model doladený na ATC)
sk.WhisperUpdate=Znovu nainštalovať prepis ATC na text pre nový Python RADIMCOM (faster-whisper, asi 200 MB)
sk.D3XX=Nainštalovať ovládač FTDI D3XX pre LimeSDR Mini
sk.Extras=Voliteľné:
sk.Broker=Vstavaný MQTT broker (namiesto samostatného, napr. Mosquitto)
sk.Rpi=Súbory pre Raspberry Pi so vzdialenými donglami (inštalačný skript, rtltcp-manager, jeho aktualizácie)
sk.Dsd=Stiahnuť dekodér DSD-FME (režim DSD, digitálny hlas; zobrazí upozornenie na patenty)
sk.Tetra=Dekodér TETRA (EXPERIMENTÁLNY; zobrazí právne upozornenie, stiahne rečový kodek z ETSI)
sk.TetraNotice=Dekodér TETRA (EXPERIMENTÁLNY): prečítajte si%n%n- Siete TETRA sú neverejné rádiové siete. „Nešifrované“ neznamená „verejné“: v mnohých krajinách je zakázané počúvať vysielanie, ktoré vám nie je určené, alebo nahrávať, využívať či šíriť, čo ste počuli. Zistite si, čo dovoľuje zákon vašej krajiny, a prijímajte len to, čo smiete. Rozhodnutie a zodpovednosť sú na vás.%n%n- RADIMCOM nič nedešifruje. Šifrované hovory zostanú stíšené.%n%n- Rečový kodek je majetkom ETSI a môžu sa naň vzťahovať patenty; na jeho použitie môže byť vo vašej krajine potrebná licencia. Nie je súčasťou RADIMCOM: inštalátor stiahne jeho zdrojový kód z etsi.org a preloží ho na tomto PC.%n%n- Je experimentálny, bez akejkoľvek záruky.%n%nSúhlasíte s tým a chcete nainštalovať dekodér TETRA?
sk.Autostart=Spúšťať RADIMCOM so štartom Windows (v oblasti oznámení)
sk.SdrSetup=Nastaviť SDR dongly a spustiť RADIMCOM (najprv dongly pripojte)
sk.Launch=Spustiť RADIMCOM
sk.DataFolder=Priečinok s dátami RADIMCOM
sk.SdrSetupIcon=RADIMCOM nastavenie SDR
sk.ServerConsole=RADIMCOM v konzole (riešenie problémov)
sk.DevCopy=Tento priečinok je vývojová kópia RADIMCOM (git). Zvoľte iný priečinok.
sk.Running=RADIMCOM je spustený. Ukončite ho (ikona v oblasti oznámení, pravé tlačidlo, Exit RADIMCOM) a kliknite na Opakovať.
sk.DelData=Vymazať aj vaše dáta RADIMCOM (nastavenia, pamäte, logy, nahrávky) v%n%1?
sk.Upgrade=Upgrade: RADIMCOM v tomto priečinku sa aktualizuje na {#AppVersion}. Vaše dáta (priečinok data\: nastavenia, pamäte, logy, nahrávky) zostanú.
sk.UpgradeZip=Upgrade: v tomto priečinku je staršia verzia RADIMCOM (0.114 alebo staršia, inštalovaná zo zipu). Aktualizuje sa na {#AppVersion} a stane sa z nej aplikácia RADIMCOM (vlastné okno, ikona v oblasti oznámení, vlastný Python). Vaše dáta (priečinok data\: nastavenia, pamäte, logy, nahrávky) zostanú.
sk.NewInstall=Nová inštalácia (v tomto priečinku nie je RADIMCOM). Ak máte staršiu verziu RADIMCOM, zvoľte jej priečinok a aktualizuje sa.
sk.Console=RADIMCOM z tohto priečinka beží v okne konzoly (start.bat). Zatvorte toto okno a kliknite na Opakovať.
sk.DsdUpdate=Aktualizovať dekodér DSD-FME na verziu, ktorú tento RADIMCOM potrebuje (zobrazí upozornenie na patenty)
cs.Drivers=USB ovladače (vyžádají si práva správce):
cs.Zadig=Spustit Zadig: ovladač WinUSB pro RTL-SDR dongly a Airspy (jednou pro každý dongle, který je na tomto PC nový)
cs.ZadigNote=RTL-SDR dongle (nebo Airspy), který ještě nebyl na tomto PC nainstalován, potřebuje ovladač WinUSB: zaškrtněte Zadig výše. Instalátor vysvětlí, co v něm udělat.
cs.ZadigHelp=Nyní se spustí Zadig (vyžádá si práva správce). Každý dongle, který ještě nebyl na tomto PC nainstalován, potřebuje jednou ovladač WinUSB:%n%n1. Připojte dongle.%n2. Menu Options: zaškrtněte List All Devices.%n3. V seznamu vyberte „Bulk-In, Interface (Interface 0)“ (někdy „RTL2838UHIDIR“; Airspy: „AIRSPY“).%n    NEVYBÍREJTE klávesnici, myš ani jiná zařízení.%n4. Vpravo nechte WinUSB a klikněte na Replace Driver (nebo Install Driver); počkejte na „successfully installed“.%n5. Zopakujte pro každý další dongle a Zadig zavřete.%n%nDongle, který už s WinUSB funguje (např. v SDR#), můžete přeskočit. Více v DRIVERS.txt.
cs.Whisper=Stáhnout přepis hlasu ATC na text (Whisper, asi 1,7 GB: faster-whisper + model doladěný na ATC)
cs.WhisperUpdate=Znovu nainstalovat přepis ATC na text pro nový Python RADIMCOM (faster-whisper, asi 200 MB)
cs.D3XX=Nainstalovat ovladač FTDI D3XX pro LimeSDR Mini
cs.Extras=Volitelné:
cs.Broker=Vestavěný MQTT broker (místo samostatného, např. Mosquitto)
cs.Rpi=Soubory pro Raspberry Pi se vzdálenými dongly (instalační skript, rtltcp-manager, jeho aktualizace)
cs.Dsd=Stáhnout dekodér DSD-FME (režim DSD, digitální hlas; zobrazí upozornění na patenty)
cs.Tetra=Dekodér TETRA (EXPERIMENTÁLNÍ; zobrazí právní upozornění, stáhne řečový kodek z ETSI)
cs.TetraNotice=Dekodér TETRA (EXPERIMENTÁLNÍ): přečtěte si%n%n- Sítě TETRA jsou neveřejné rádiové sítě. „Nešifrované“ neznamená „veřejné“: v mnoha zemích je zakázáno poslouchat vysílání, které vám není určeno, nebo nahrávat, využívat či šířit, co jste slyšeli. Zjistěte si, co dovoluje zákon vaší země, a přijímejte jen to, co smíte. Rozhodnutí a odpovědnost jsou na vás.%n%n- RADIMCOM nic nedešifruje. Šifrované hovory zůstanou ztlumené.%n%n- Řečový kodek je majetkem ETSI a mohou se na něj vztahovat patenty; k jeho použití může být ve vaší zemi potřebná licence. Není součástí RADIMCOM: instalátor stáhne jeho zdrojový kód z etsi.org a přeloží ho na tomto PC.%n%n- Je experimentální, bez jakékoli záruky.%n%nSouhlasíte s tím a chcete nainstalovat dekodér TETRA?
cs.Autostart=Spouštět RADIMCOM se startem Windows (v oznamovací oblasti)
cs.SdrSetup=Nastavit SDR dongly a spustit RADIMCOM (nejprve dongly připojte)
cs.Launch=Spustit RADIMCOM
cs.DataFolder=Složka s daty RADIMCOM
cs.SdrSetupIcon=RADIMCOM nastavení SDR
cs.ServerConsole=RADIMCOM v konzoli (řešení problémů)
cs.DevCopy=Tato složka je vývojová kopie RADIMCOM (git). Zvolte jinou složku.
cs.Running=RADIMCOM běží. Ukončete ho (ikona v oznamovací oblasti, pravé tlačítko, Exit RADIMCOM) a klikněte na Opakovat.
cs.DelData=Smazat i vaše data RADIMCOM (nastavení, paměti, logy, nahrávky) v%n%1?
cs.Upgrade=Upgrade: RADIMCOM v této složce se aktualizuje na {#AppVersion}. Vaše data (složka data\: nastavení, paměti, logy, nahrávky) zůstanou.
cs.UpgradeZip=Upgrade: v této složce je starší verze RADIMCOM (0.114 nebo starší, instalovaná ze zipu). Aktualizuje se na {#AppVersion} a stane se z ní aplikace RADIMCOM (vlastní okno, ikona v oznamovací oblasti, vlastní Python). Vaše data (složka data\: nastavení, paměti, logy, nahrávky) zůstanou.
cs.NewInstall=Nová instalace (v této složce není RADIMCOM). Pokud máte starší verzi RADIMCOM, zvolte její složku a aktualizuje se.
cs.Console=RADIMCOM z této složky běží v okně konzole (start.bat). Zavřete toto okno a klikněte na Opakovat.
cs.DsdUpdate=Aktualizovat dekodér DSD-FME na verzi, kterou tento RADIMCOM potřebuje (zobrazí upozornění na patenty)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:Autostart}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "zadig"; Description: "{cm:Zadig}"; GroupDescription: "{cm:Drivers}"; Flags: unchecked
Name: "d3xx"; Description: "{cm:D3XX}"; GroupDescription: "{cm:Drivers}"; Flags: unchecked
; DSD-FME: offered for a new installation; at an upgrade only when the installed one is of another version
Name: "dsd"; Description: "{cm:Dsd}"; GroupDescription: "{cm:Extras}"; Flags: unchecked; Check: (not IsUpgrade) and (not DsdInstalled)
Name: "dsdupdate"; Description: "{cm:DsdUpdate}"; GroupDescription: "{cm:Extras}"; Check: DsdOutdated
; TETRA: ticked = lib\tetra with our receiver, after the legal notice (TetraNotice); its voice decoder is made by install_tetra.py
Name: "tetra"; Description: "{cm:Tetra}"; GroupDescription: "{cm:Extras}"; Flags: unchecked
; optional parts of the program: unticked = their files are not installed (and removed by an upgrade)
Name: "broker"; Description: "{cm:Broker}"; GroupDescription: "{cm:Extras}"; Flags: unchecked
Name: "rpi"; Description: "{cm:Rpi}"; GroupDescription: "{cm:Extras}"
; ATC speech to text (install_atc.py): offered while lib\whisper is missing; again when it was made for another Python
Name: "whisper"; Description: "{cm:Whisper}"; GroupDescription: "{cm:Extras}"; Flags: unchecked; Check: not WhisperInstalled
Name: "whisperupdate"; Description: "{cm:WhisperUpdate}"; GroupDescription: "{cm:Extras}"; Check: WhisperOutdated

[InstallDelete]
; a clean Python and web interface on every upgrade (no leftovers of older package versions)
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\__pycache__"
; an older zip installation upgraded with the setup: its own Python environment and upgrade scripts are not needed
Type: filesandordirs; Name: "{app}\.venv"
Type: files; Name: "{app}\upgrade.bat"
Type: files; Name: "{app}\install.bat"
Type: files; Name: "{app}\UPGRADE.txt"
Type: files; Name: "{app}\mqttbroker.py"; Check: not WizardIsTaskSelected('broker')
Type: filesandordirs; Name: "{app}\rpi"; Check: not WizardIsTaskSelected('rpi')
Type: filesandordirs; Name: "{app}\lib\tetra"; Check: not WizardIsTaskSelected('tetra')

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Excludes: "\data\*,\install.bat,\config.json,\mqttbroker.py,\rpi,\lib\tetra"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#BuildDir}\mqttbroker.py"; DestDir: "{app}"; Tasks: broker; Flags: ignoreversion
Source: "{#BuildDir}\rpi\*"; DestDir: "{app}\rpi"; Tasks: rpi; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#BuildDir}\lib\tetra\*"; DestDir: "{app}\lib\tetra"; Tasks: tetra; Flags: ignoreversion skipifsourcedoesntexist
; the configuration template: only for a new installation (data\ belongs to the user)
Source: "{#BuildDir}\config.json"; DestDir: "{app}\data"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
Name: "{app}\data"; Flags: uninsneveruninstall

[Icons]
Name: "{autoprograms}\RADIMCOM"; Filename: "{app}\RADIMCOM.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\RADIMCOM"; Filename: "{app}\RADIMCOM.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autostartup}\RADIMCOM"; Filename: "{app}\RADIMCOM.exe"; Parameters: "--tray"; WorkingDir: "{app}"; Tasks: autostart
Name: "{group}\{cm:SdrSetupIcon}"; Filename: "{app}\RADIMCOM.exe"; Parameters: "--setup"; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 21
Name: "{group}\{cm:DataFolder}"; Filename: "{app}\data"
Name: "{group}\{cm:ServerConsole}"; Filename: "{app}\start.bat"; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 138
Name: "{group}\{cm:UninstallProgram,RADIMCOM}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\drivers\zadig.exe"; Tasks: zadig; Flags: shellexec waituntilterminated skipifsilent; BeforeInstall: ZadigHelp
Filename: "{app}\drivers\FTD3XXDriver_WHQLCertified_v1.3.0.4_Installer.exe"; Tasks: d3xx; Flags: shellexec waituntilterminated skipifsilent
Filename: "{cmd}"; Parameters: "/c install_dsd.bat"; WorkingDir: "{app}"; Tasks: dsd dsdupdate; Flags: waituntilterminated skipifsilent
Filename: "{cmd}"; Parameters: "/c install_tetra.bat --yes"; WorkingDir: "{app}"; Tasks: tetra; Flags: waituntilterminated skipifsilent; Check: not TetraInstalled
Filename: "{cmd}"; Parameters: "/c install_atc.bat --yes"; WorkingDir: "{app}"; Tasks: whisper whisperupdate; Flags: waituntilterminated skipifsilent
; a new installation: the SDR setup in the RADIMCOM window, then RADIMCOM starts by itself; an upgrade: just RADIMCOM
Filename: "{app}\RADIMCOM.exe"; Parameters: "--setup"; WorkingDir: "{app}"; Description: "{cm:SdrSetup}"; Flags: postinstall nowait skipifsilent; Check: not IsUpgrade
Filename: "{app}\RADIMCOM.exe"; WorkingDir: "{app}"; Description: "{cm:Launch}"; Flags: postinstall nowait; Check: IsUpgrade or WizardSilent

[UninstallRun]
; a running RADIMCOM stops its server and ends (waits up to 30 s)
Filename: "{app}\RADIMCOM.exe"; Parameters: "--exit"; Flags: waituntilterminated; RunOnceId: "StopShell"

[UninstallDelete]
; created while running (compiled Python, the downloaded DSD-FME decoder, WebView2 cache stays in data\)
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\lib"
Type: filesandordirs; Name: "{app}\static"

[Code]
var
  Notes: array of TNewStaticText;
  TetraAccepted: Boolean;            { the legal notice of the TETRA decoder }
  Installing, WasThere: Boolean;     { fixed when the copying starts: then RADIMCOM.exe is always there }

{ the folder chosen on the folder page (before it: the default or the previous one) }
function Dir: String;
begin
  Result := AddBackslash(WizardDirValue);
end;

{ RADIMCOM is already in the folder: installed by this setup (RADIMCOM.exe) or from a zip (data\config.json) }
function IsUpgrade: Boolean;
begin
  if Installing then Result := WasThere
  else Result := FileExists(Dir + 'data\config.json') or FileExists(Dir + 'RADIMCOM.exe');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    WasThere := IsUpgrade;
    Installing := True;
  end;
end;

function IsZipInstall: Boolean;
begin
  Result := IsUpgrade and not FileExists(Dir + 'RADIMCOM.exe');
end;

{ the voice decoder of the TETRA page, made on this PC: an upgrade keeps it and does not ask again }
function TetraInstalled: Boolean;
begin
  Result := FileExists(Dir + 'lib\tetra\tetra_voice.exe');
end;

function DsdInstalled: Boolean;
begin
  Result := FileExists(Dir + 'lib\dsd-fme\dsd-fme.exe');
end;

{ install_dsd.py writes lib\dsd-fme\VERSION.txt; without it: 20260715, the only version before }
function DsdOutdated: Boolean;
var
  V: AnsiString;
begin
  Result := False;
  if not DsdInstalled then Exit;
  if not LoadStringFromFile(Dir + 'lib\dsd-fme\VERSION.txt', V) then V := '20260715';
  Result := Trim(String(V)) <> '{#DsdVersion}';
end;

{ install_atc.py: faster-whisper in lib\whisper, PYTHON.txt = the Python X.Y it was installed for }
function WhisperInstalled: Boolean;
begin
  Result := FileExists(Dir + 'lib\whisper\faster_whisper\__init__.py');
end;

function WhisperOutdated: Boolean;
var
  V: AnsiString;
begin
  Result := False;
  if not WhisperInstalled then Exit;
  if not LoadStringFromFile(Dir + 'lib\whisper\PYTHON.txt', V) then V := '';
  Result := Trim(String(V)) <> '{#PythonAbi}';
end;

{ before Zadig starts: what to do in it }
procedure ZadigHelp;
begin
  MsgBox(CustomMessage('ZadigHelp'), mbInformation, MB_OK);
end;

function NoteText: String;
begin
  if IsZipInstall then Result := CustomMessage('UpgradeZip')
  else if IsUpgrade then Result := CustomMessage('Upgrade')
  else Result := CustomMessage('NewInstall');
end;

procedure UpdateNotes;
var
  I: Integer;
begin
  for I := 0 to GetArrayLength(Notes) - 1 do
  begin
    Notes[I].Caption := NoteText;
    if IsUpgrade then Notes[I].Font.Color := clGreen else Notes[I].Font.Color := clWindowText;
  end;
end;

{ a note at the bottom of a page: new installation / upgrade }
function AddNote(Page: TWizardPage; Top: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Left := 0;
  Result.Width := Page.SurfaceWidth;
  Result.Top := Top;
  Result.Height := Page.SurfaceHeight - Top;
  Result.Font.Style := [fsBold];
end;

procedure DirChanged(Sender: TObject);
begin
  UpdateNotes;
end;

procedure InitializeWizard;
var
  D: Integer;
  Z: TNewStaticText;
begin
  { the tasks page: a note under the list that a dongle new to this PC needs Zadig }
  D := ScaleY(58);
  WizardForm.TasksList.Height := WizardForm.TasksList.Height - D;
  Z := TNewStaticText.Create(WizardForm);
  Z.Parent := WizardForm.SelectTasksPage;
  Z.AutoSize := False;
  Z.WordWrap := True;
  Z.Left := WizardForm.TasksList.Left;
  Z.Width := WizardForm.TasksList.Width;
  Z.Top := WizardForm.TasksList.Top + WizardForm.TasksList.Height + ScaleY(6);
  Z.Height := D - ScaleY(6);
  Z.Font.Style := [fsBold];
  Z.Caption := CustomMessage('ZadigNote');
  { the first page (licence): the licence text shorter, the note under it }
  D := ScaleY(66);
  WizardForm.LicenseMemo.Height := WizardForm.LicenseMemo.Height - D;
  WizardForm.LicenseAcceptedRadio.Top := WizardForm.LicenseAcceptedRadio.Top - D;
  WizardForm.LicenseNotAcceptedRadio.Top := WizardForm.LicenseNotAcceptedRadio.Top - D;
  SetArrayLength(Notes, 2);
  Notes[0] := AddNote(PageFromID(wpLicense), WizardForm.LicenseNotAcceptedRadio.Top + WizardForm.LicenseNotAcceptedRadio.Height + ScaleY(4));
  Notes[1] := AddNote(PageFromID(wpSelectDir), WizardForm.DiskSpaceLabel.Top + WizardForm.DiskSpaceLabel.Height + ScaleY(14));
  WizardForm.DirEdit.OnChange := @DirChanged;
  WizardForm.ReadyMemo.WordWrap := True;
  WizardForm.ReadyMemo.ScrollBars := ssVertical;
  UpdateNotes;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := NoteText + NewLine + NewLine + MemoDirInfo;
  if MemoTasksInfo <> '' then Result := Result + NewLine + NewLine + MemoTasksInfo;
end;

{ a RADIMCOM server of this folder without RADIMCOM.exe (start.bat of a zip installation: .venv or python\) }
function ConsoleRunning: Boolean;
var
  Wmi, Svc, List: Variant;
  Path: String;
begin
  Result := False;
  try
    Wmi := CreateOleObject('WbemScripting.SWbemLocator');
    Svc := Wmi.ConnectServer('.', 'root\CIMV2');
    Path := Lowercase(Dir);
    StringChangeEx(Path, '\', '\\', True);
    StringChangeEx(Path, #39, '\' + #39, True);
    StringChangeEx(Path, '_', '[_]', True);
    List := Svc.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name LIKE ' + #39 + 'python%' + #39
      + ' AND ExecutablePath LIKE ' + #39 + Path + '%' + #39);
    Result := List.Count > 0;
  except
    Result := False;      { WMI not available: nothing to tell }
  end;
end;

{ the mutex of RADIMCOM.exe running from this folder (RADIMCOM.cs: "RADIMCOM-app-" + folder, lower case, \ and : as _);
  another RADIMCOM (e.g. a development copy elsewhere) does not matter }
function AppMutexName: String;
var
  S: String;
begin
  S := Lowercase(RemoveBackslashUnlessRoot(ExpandConstant('{app}')));
  StringChangeEx(S, '\', '_', True);
  StringChangeEx(S, ':', '_', True);
  Result := 'RADIMCOM-app-' + S;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and DirExists(AddBackslash(WizardDirValue) + '.git') then
  begin
    MsgBox(CustomMessage('DevCopy'), mbError, MB_OK);
    Result := False;
  end;
  if (CurPageID = wpSelectTasks) and WizardIsTaskSelected('tetra') and not (WizardSilent or TetraAccepted or TetraInstalled) then
  begin
    TetraAccepted := MsgBox(CustomMessage('TetraNotice'), mbInformation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    if not TetraAccepted then WizardSelectTasks('!tetra');   { No: unticked, the page stays }
    Result := TetraAccepted;
  end;
end;

function RunningText: String;
begin
  if CheckForMutexes(AppMutexName) then Result := CustomMessage('Running') else Result := CustomMessage('Console');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if DirExists(ExpandConstant('{app}\.git')) then
  begin
    Result := CustomMessage('DevCopy');
    Exit;
  end;
  while CheckForMutexes(AppMutexName) or ConsoleRunning do
  begin
    if WizardSilent then
    begin
      Sleep(3000);
      if CheckForMutexes(AppMutexName) or ConsoleRunning then begin Result := RunningText; Exit; end;
    end
    else if MsgBox(RunningText, mbError, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Result := RunningText;
      Exit;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  D: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    D := ExpandConstant('{app}\data');
    if DirExists(D) and not UninstallSilent then
      if MsgBox(FmtMessage(CustomMessage('DelData'), [D]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(D, True, True, True);
    RemoveDir(ExpandConstant('{app}'));
  end;
end;
